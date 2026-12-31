"""Task management.

Tasks come from actionable speech acts only. A task re-discussed in a later
conversation updates the existing row rather than creating a second one, which
is what stops a weekly standup from producing five copies of the same
commitment.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Collection, Sequence
from zoneinfo import ZoneInfo

from app.core.identity import canonical_description
from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.core.logging import get_logger, log_event
from app.core.text import normalise
from app.core.time_utils import utc_now, validate_timezone
from app.models.analysis import (
    OWNER_GROUP,
    OWNER_SELF,
    OWNER_UNKNOWN,
    ACTIONABLE_ACTS,
    AnalysisItem,
    ConversationAnalysis,
    DateResolution,
    SpeechAct,
)
from app.models.domain import Session
from app.models.people import AttributionQuality, LabelMeans
from app.models.tasks import Task, TaskStatus
from app.services.loops import (
    LoopSide,
    OpenLoopLedger,
    build_ledger,
    classify,
    classify_person,
)
from app.services.attribution import OwnerEvidence, resolve_owner, said_by
from app.services.dedupe import content_words, dates_agree, same_commitment
from app.services.people import PersonService
from app.repositories.base import Repository

logger = get_logger(__name__)

#: Items below this confidence are not turned into tasks.
MIN_TASK_CONFIDENCE = 0.4


def task_dedupe_key(title: str, owner: str, project: str | None) -> str:
    """The exact-identity key for a task.

    The title uses `canonical_description`, not `normalise`. `normalise`
    strips punctuation, which is right for matching and wrong for identity:
    it put "Transfer -50 units" and "Transfer 50 units" in one bucket, so one
    of two different pieces of work was silently dropped. Owner and project
    keep `normalise`, because a name or a project is matched, not parsed - and
    "Investor pitch" and "investor pitch." are one project.

    See `core/identity.py`, and docs/OMI_ADOPTION_PLAN.md §E8.
    """
    return (
        f"{normalise(project or '')}"
        f"|{canonical_description(title)}"
        f"|{normalise(owner)}"
    )


def _different_people(left: str, right: str, me: Collection[str]) -> bool:
    """Whether two owners are certainly two people.

    "I'll send the report" from the user and from their professor are two
    promises, however alike the words. An unknown owner could be either, so
    it stays mergeable: a later mention settling who is the normal case.
    """
    a, b = (
        OWNER_SELF if normalise(o) in me else normalise(o) for o in (left, right)
    )
    return a != b and not {a, b} & {OWNER_UNKNOWN, OWNER_GROUP, ""}


class TaskService:
    def __init__(
        self,
        *,
        tasks: Repository[Task],
        people: PersonService | None = None,
    ) -> None:
        self._tasks = tasks
        # Optional so tests and older call sites keep working: with no
        # person service, `owner_person_id` simply stays None, which is
        # the same state as an unattributable owner.
        self._people = people

    # --- creation from analysis -------------------------------------------

    async def create_from_analysis(
        self, session: Session, analysis: ConversationAnalysis
    ) -> list[Task]:
        """Create or update tasks for this conversation's actionable items."""
        if analysis.degraded:
            return []

        existing = await self._tasks.list(user_id=session.user_id)
        by_key = {task.dedupe_key: task for task in existing if task.dedupe_key}
        # A conversation read a second time ("Try again", or the hourly
        # retry) must not bring back what the user already removed or ticked
        # off from it. A *later* conversation still can: that is a new mention.
        settled = [
            task
            for task in existing
            if not task.is_open and session.id in task.source_session_ids
        ]
        touched: list[Task] = []
        me = (
            {normalise(n) for n in await self._people.self_names(session.user_id)}
            if self._people is not None
            else set()
        )

        for item in analysis.items:
            if item.act not in ACTIONABLE_ACTS:
                continue  # suggestions and questions are never tasks
            if item.confidence < MIN_TASK_CONFIDENCE:
                continue

            # "self" is not an owner, it is a question with a known
            # shape: whoever was speaking. Resolving it here, against who
            # was in the conversation, is what turns 83% of tasks from
            # ownerless into attributed - or into a question worth asking.
            owner, evidence, candidates = resolve_owner(
                item, analysis, session
            )
            item = item.model_copy(update={"owner": owner})

            key = task_dedupe_key(item.title, item.owner, item.project)
            # The model was shown this user's open tasks and asked to name
            # the one an item changes. A named, open task is the same
            # commitment even when the dates disagree - which is exactly the
            # case the date gate below refuses, and why a moved deadline
            # used to become a second task. The date itself is not moved
            # here: a changed confident date is a memory conflict the user
            # settles (see `_merge`).
            current = self._superseded_open_task(item, existing)
            if current is None:
                current = self._same_thing_already_open(item, existing, me)
            if current is None:
                # The exact-title path, kept for titles that reduce to no
                # content words at all ("remind me tomorrow"), which the
                # relaxed match deliberately refuses to identify.
                #
                # Gated on the date, which it never was: the key is
                # title+owner+project, so the SAME words on two different
                # days were one task. "Do work" due Friday and "Do work"
                # due Monday are two pieces of work, and merging them lost
                # one of them silently.
                exact = by_key.get(key)
                if (
                    exact is not None
                    and exact.is_open
                    and dates_agree(item.due.date, exact.due_date)
                ):
                    current = exact

            person_id = await self._resolve_owner(session, item)

            if current is None and any(
                key == task.dedupe_key
                or same_commitment(
                    item.title,
                    task.title,
                    left_due=item.due.date,
                    right_due=task.due_date,
                )
                for task in settled
            ):
                continue

            if current is None:
                task = self._build(item, session, key)
                task.owner_person_id = person_id
                task.owner_evidence = evidence.value
                task.owner_candidates = candidates
                task.said_by = said_by(item, session)
                await self._tasks.put(task)
                by_key[key] = task
                touched.append(task)
                continue

            merged = self._merge(current, item, session)
            if (
                not current.edited
                and current.owner == OWNER_UNKNOWN
                and owner != OWNER_UNKNOWN
            ):
                # A later mention settled who. Same reasoning as a vague
                # deadline being pinned down later.
                current.owner = owner
                current.owner_evidence = evidence.value
                current.owner_candidates = candidates
                merged = True
            elif (
                current.owner_evidence == OwnerEvidence.UNRESOLVED_SPEAKER
                and not current.owner_candidates
            ):
                current.owner_candidates = candidates
                merged = True

            if (
                person_id
                and current.owner_person_id != person_id
                and not OwnerEvidence(
                    current.owner_evidence
                ).is_authoritative
            ):
                # A later conversation named someone we could not identify
                # the first time. Filling it in is the point of the alias
                # learning in PersonService.
                #
                # Gated on authority, which it was not. `current.edited`
                # guards the owner *string* above, and this guarded nothing -
                # so an inference could reassign a task the user had already
                # settled. The ledger reads `owner_person_id` before
                # `owner` (`classify_person(person) or classify(...)`), so
                # that silently moved a user-assigned task into another
                # person's column while the string they typed stayed put.
                current.owner_person_id = person_id
                merged = True
            if merged:
                await self._tasks.put(current)
                touched.append(current)

        if touched:
            log_event(
                logger,
                "tasks.written",
                session_id=session.id,
                count=len(touched),
            )
        return touched

    async def _resolve_owner(
        self, session: Session, item: AnalysisItem
    ) -> str | None:
        """The `Person` this item's owner denotes, if any.

        Never raises: identity resolution failing must not stop a commitment
        being recorded. A task with no person attached is still a task.
        """
        if self._people is None:
            return None
        try:
            person = await self._people.resolve_or_create(
                session.user_id, item.owner, session_id=session.id
            )
        except Exception:  # pragma: no cover - defensive
            return None
        if person is None:
            return None

        # The extractor named them. Counted as `auto_named` and never as
        # `voice_confirmed`: this is a name in a transcript, and a name is
        # not a voice. See `LabelEvidence`.
        try:
            await self._people.record_label(person.id, LabelMeans.AUTO_NAMED)
        except Exception:  # pragma: no cover - a count is not worth a failure
            pass
        return person.id

    async def create_by_hand(
        self,
        *,
        user_id: str,
        title: str,
        tz: str,
        due_date: dt.date | None = None,
        due_time: dt.time | None = None,
        duration_min: int | None = None,
        task_id: str | None = None,
    ) -> Task:
        """A task the user typed in: theirs, and certain, because they said so.

        Nothing is guessed. A time without a day is refused rather than put
        on today.
        """
        validate_timezone(tz)
        title = title.strip()
        if not title:
            raise ValidationError("title must not be blank")
        if due_time is not None and due_date is None:
            raise ValidationError("a time needs a day")
        if task_id is not None and (already := await self._tasks.get(task_id)):
            if already.user_id != user_id:
                raise ConflictError("That id is taken.")
            return already

        task = Task(
            **({"id": task_id} if task_id else {}),
            user_id=user_id,
            title=title,
            owner=OWNER_SELF,
            owner_evidence=OwnerEvidence.USER_ASSIGNED.value,
            act=SpeechAct.COMMITMENT,
            tz=tz,
            due_date=due_date,
            due_time=due_time,
            due_resolution=(
                DateResolution.CONFIDENT if due_date else DateResolution.NONE
            ),
            duration_min=duration_min,
            dedupe_key=task_dedupe_key(title, OWNER_SELF, None),
            edited=True,
            by_hand=True,
        )
        await self._tasks.put(task)
        log_event(logger, "task.added_by_hand", task_id=task.id, dated=bool(due_date))
        return task

    async def _resolve_person_named(
        self, user_id: str, name: str
    ) -> str | None:
        """The `Person` a user-typed owner name denotes, creating them if new.

        Separate from `_resolve_owner`, which takes an extracted item and
        counts the result as `auto_named`. A name the user typed is not an
        extraction and must not be counted as one; the caller records it as
        assigned or corrected.
        """
        if self._people is None:
            return None
        try:
            person = await self._people.resolve_or_create(user_id, name)
        except Exception:  # pragma: no cover - defensive, as above
            return None
        return person.id if person else None

    @staticmethod
    def _build(item: AnalysisItem, session: Session, key: str) -> Task:
        return Task(
            user_id=session.user_id,
            title=item.title,
            owner=item.owner,
            act=item.act,
            project=item.project,
            tz=session.tz,
            due_date=item.due.date,
            due_time=item.due.time,
            due_raw=item.due.raw,
            due_resolution=item.due.resolution,
            source_session_ids=[session.id],
            source_quotes=[item.source_quote],
            dedupe_key=key,
        )

    @staticmethod
    def _superseded_open_task(
        item: AnalysisItem, existing: list[Task]
    ) -> Task | None:
        """The open task this item says it changes, matched by exact title."""
        wanted = normalise(item.supersedes or "")
        if not wanted:
            return None
        for task in sorted(existing, key=lambda t: t.created_at):
            if task.is_open and normalise(task.title) == wanted:
                return task
        return None

    async def moves_in(
        self, session: Session, analysis: ConversationAnalysis
    ) -> list[tuple[Task, AnalysisItem]]:
        """Open tasks this conversation gives a new, certain date.

        The model names the task it changes (`supersedes`, matched by exact
        title against what it was shown). The task is not moved here: a
        certain date only changes when the user approves it, so each move
        goes on to `ActionEngine.propose_moves` as an approval. Any act
        counts - "I'll do it Saturday instead" often reads as an update,
        not as a new commitment.
        """
        if analysis.degraded:
            return []
        existing = await self._tasks.list(user_id=session.user_id)
        moves: list[tuple[Task, AnalysisItem]] = []
        for item in analysis.items:
            if (
                item.due.resolution is not DateResolution.CONFIDENT
                or item.due.date is None
            ):
                continue
            task = self._superseded_open_task(item, existing)
            if task is None:
                continue
            if task.due_date == item.due.date and (
                item.due.time is None or task.due_time == item.due.time
            ):
                continue  # said again, not moved
            moves.append((task, item))
        return moves

    async def open_titles_for(
        self, user_id: str, text: str, *, limit: int = 12
    ) -> list[str]:
        """Open tasks this text seems to be about, for the analysis prompt.

        Ranked by shared content words, so a conversation about the Jaipur
        trip is shown the Jaipur tasks, not the user's whole list. A task
        sharing no word is left out: showing everything would invite the
        model to "change" tasks this conversation never mentioned.
        """
        spoken = content_words(text)
        scored: list[tuple[int, Task]] = []
        for task in await self._tasks.list(user_id=user_id):
            if not task.is_open:
                continue
            shared = len(content_words(task.title) & spoken)
            if shared:
                scored.append((shared, task))
        scored.sort(key=lambda pair: (-pair[0], pair[1].created_at))
        lines: list[str] = []
        for _shared, task in scored[:limit]:
            due = f" (due {task.due_date.isoformat()})" if task.due_date else ""
            lines.append(f'"{task.title}"{due}')
        return lines

    @staticmethod
    def _same_thing_already_open(
        item: AnalysisItem, existing: list[Task], me: Collection[str] = ()
    ) -> Task | None:
        """An open task that is this same commitment, phrased differently.

        The exact-key lookup above catches a word-for-word repeat, which is
        not how people speak. Over six days of real use the same interview
        was described five different ways and became five tasks; see
        `services/dedupe` for what distinguishes a rephrasing from a
        genuinely different commitment.

        Only OPEN tasks are considered. A task the user has completed must
        not absorb a new mention: if they ticked off "interview" last week
        and an interview comes up again, that is a new one, and quietly
        reopening the old task would hide it.

        The oldest match wins, so repeated mentions converge on one record
        instead of chaining through a series of near-matches.
        """
        for task in sorted(existing, key=lambda t: t.created_at):
            if not task.is_open or _different_people(item.owner, task.owner, me):
                continue
            if same_commitment(
                item.title,
                task.title,
                left_due=item.due.date,
                right_due=task.due_date,
            ):
                return task
        return None

    @staticmethod
    def _merge(task: Task, item: AnalysisItem, session: Session) -> bool:
        """Fold a re-mention into an existing task. True if anything changed."""
        changed = False

        if session.id not in task.source_session_ids:
            task.source_session_ids.append(session.id)
            changed = True
        if item.source_quote not in task.source_quotes:
            task.source_quotes.append(item.source_quote)
            changed = True

        # A later conversation that pins down a previously vague deadline is
        # an improvement; one that contradicts a confident date is handled as
        # a memory conflict, not by silently moving the task.
        if (
            item.due.resolution is DateResolution.CONFIDENT
            and task.due_resolution is not DateResolution.CONFIDENT
        ):
            task.due_date = item.due.date
            task.due_time = item.due.time
            task.due_raw = item.due.raw
            task.due_resolution = item.due.resolution
            changed = True

        # Never overwrite a user's edit with a fresh extraction.
        if not task.edited and task.owner == "unknown" and item.owner != "unknown":
            task.owner = item.owner
            changed = True

        if changed:
            task.touch()
        return changed

    # --- reading ----------------------------------------------------------

    async def get(self, task_id: str, *, user_id: str | None = None) -> Task:
        """`user_id` limits it to that person's own. Somebody else's task is
        "not found", so an id says nothing about whether it exists."""
        task = await self._tasks.get(task_id)
        if task is None or (user_id is not None and task.user_id != user_id):
            raise NotFoundError(f"Task not found: {task_id}")
        return task

    async def list_tasks(
        self,
        *,
        user_id: str | None = None,
        status: TaskStatus | None = None,
        owner: str | None = None,
        project: str | None = None,
        overdue_only: bool = False,
        needs_clarification_only: bool = False,
    ) -> list[Task]:
        filters: dict[str, object] = {}
        if user_id:
            filters["user_id"] = user_id
        if status:
            filters["status"] = status
        tasks = await self._tasks.list(**filters)

        if owner:
            wanted = normalise(owner)
            tasks = [t for t in tasks if normalise(t.owner) == wanted]
        if project:
            wanted = normalise(project)
            tasks = [t for t in tasks if normalise(t.project or "") == wanted]
        if overdue_only:
            tasks = [t for t in tasks if t.is_overdue(self._today(t))]
        if needs_clarification_only:
            tasks = [t for t in tasks if t.needs_clarification]

        # Dated work first, soonest first; undated work after it.
        return sorted(
            tasks,
            key=lambda t: (t.due_date is None, t.due_date or dt.date.max, t.title),
        )

    async def open_loops(
        self,
        *,
        user_id: str,
        self_names: Sequence[str] = (),
        tz: str = "UTC",
    ) -> OpenLoopLedger:
        """What the user owes, and what the user is owed.

        `tz` decides what "today" and "days open" mean. Judging either in UTC
        would report a task as overdue during the user's own evening.
        """
        tasks = await self._tasks.list(user_id=user_id, status=TaskStatus.PENDING)
        try:
            now = utc_now().astimezone(ZoneInfo(tz))
        except Exception:
            now = utc_now()

        people: dict[str, object] = {}
        if self._people is not None:
            for person in await self._people.list_people(user_id):
                people[person.id] = person
                # Merged-away ids still resolve, so a task written before a
                # merge is not orphaned into `unattributed` by it.
                for absorbed in person.merged_from:
                    people[absorbed] = person
            if not self_names:
                self_names = await self._people.self_names(user_id)

        return build_ledger(
            tasks,
            self_names=self_names,
            people=people,  # type: ignore[arg-type]
            today=now.date(),
            now=now,
        )

    async def attribution_quality(self, user_id: str) -> AttributionQuality:
        """How well we are answering "who said this", from stored rows alone.

        Deliberately not a projection. `resolvable_by_owner_voice` counts the
        open work where somebody took something on and the only open question
        was whether that somebody was the user - which an owner voiceprint
        could have settled. It does not claim enrolment would have answered
        correctly, only that it would have had the chance.
        """
        report = AttributionQuality()

        if self._people is not None:
            for person in await self._people.list_people(user_id):
                tally = person.label_evidence
                for means in LabelMeans:
                    setattr(
                        report.totals,
                        means.value,
                        getattr(report.totals, means.value)
                        + getattr(tally, means.value),
                    )
                # Majority-human, and enough labels for that to mean
                # something rather than being one correction out of one.
                if tally.total >= 3 and tally.human_share > 0.5:
                    report.people_needing_correction.append(
                        person.canonical_name
                    )

        for task in await self._tasks.list(
            user_id=user_id, status=TaskStatus.PENDING
        ):
            if task.owner != OWNER_UNKNOWN:
                continue
            report.unattributed_open += 1
            if OwnerEvidence(task.owner_evidence).should_ask:
                # `should_ask` is exactly this condition and already carries
                # the reasoning: a speaker said "I will" and more than one
                # person could have been speaking. "Unknown" with no
                # candidates is an absence, not a question, and no
                # voiceprint would have helped.
                report.resolvable_by_owner_voice += 1

        report.people_needing_correction.sort()
        return report

    @staticmethod
    def _today(task: Task) -> dt.date:
        """Today in the task's own timezone."""
        try:
            return utc_now().astimezone(ZoneInfo(task.tz)).date()
        except Exception:  # pragma: no cover - defensive, tz validated on write
            return utc_now().date()

    async def sides(self, user_id: str, tasks: Sequence[Task]) -> dict[str, LoopSide]:
        """Whose each task is, by the same rule as the open-loops ledger."""
        if self._people is None:
            return {t.id: classify(t.owner, ()) for t in tasks}
        people = {}
        for person in await self._people.list_people(user_id):
            for key in (person.id, *person.merged_from):
                people[key] = person
        me = await self._people.self_names(user_id)
        return {
            t.id: classify_person(people.get(t.owner_person_id or ""))
            or classify(t.owner, me)
            for t in tasks
        }

    def is_overdue(self, task: Task) -> bool:
        return task.is_overdue(self._today(task))

    # --- mutation ---------------------------------------------------------

    async def update(
        self,
        task_id: str,
        *,
        title: str | None = None,
        owner: str | None = None,
        status: TaskStatus | None = None,
        due_date: dt.date | None = None,
        due_time: dt.time | None = None,
        duration_min: int | None = None,
        project: str | None = None,
        owner_person_id: str | None = None,
        clear_due: bool = False,
        important: bool | None = None,
        user_id: str | None = None,
    ) -> Task:
        task = await self.get(task_id, user_id=user_id)
        if important is not None:
            task.important = important
        # Read before anything is changed: whether we had given an answer is
        # what separates a correction from a first assignment.
        had_answer = (
            task.owner != OWNER_UNKNOWN
            and OwnerEvidence(task.owner_evidence).is_attributed
        )

        if owner_person_id is not None:
            # Set by participant labelling, which is certain evidence:
            # the extracted owner matched this person AND the user told
            # us they were there.
            task.owner_person_id = owner_person_id

        if title is not None:
            if not title.strip():
                raise ValidationError("title must not be blank")
            task.title = title.strip()
        if owner is not None:
            task.owner = owner.strip() or OWNER_UNKNOWN
            # A person has now said who it was, and that outranks everything
            # the pipeline inferred. The same method two blocks below marks a
            # date the user sets as CONFIDENT "by definition"; an owner they
            # set was leaving the evidence reading `unresolved_speaker`, so
            # the task still answered `should_ask` and the app would keep
            # asking a question that had been answered.
            if task.owner == OWNER_UNKNOWN:
                # Clearing it is an answer too - "I do not know either" - but
                # not an attribution, so it must not claim to be one.
                task.owner_evidence = OwnerEvidence.UNKNOWN.value
            else:
                task.owner_evidence = OwnerEvidence.USER_ASSIGNED.value
            # The question is settled, so the candidates go. Leaving them
            # would let a later card re-offer the alternatives to somebody
            # who has already chosen between them.
            task.owner_candidates = []

            # The person link must follow the name, or it contradicts it.
            #
            # This was the worst of the three: correcting the owner set the
            # string and left `owner_person_id` pointing at whoever it named
            # before. `services/loops.py` reads the link first
            # (`classify_person(person) or classify(...)`), so a correction
            # looked right in the task list and did nothing at all in the
            # ledger - the one screen the correction was made for.
            if self._people is not None:
                if task.owner == OWNER_UNKNOWN:
                    task.owner_person_id = None
                else:
                    task.owner_person_id = await self._resolve_person_named(
                        task.user_id, task.owner
                    )

            # Counted by how it was earned, and the two are different
            # questions: assigning where we had nothing is the correction
            # flow working, correcting an answer we gave is the pipeline
            # being wrong.
            if task.owner_person_id and self._people is not None:
                await self._people.record_label(
                    task.owner_person_id,
                    LabelMeans.USER_CORRECTED
                    if had_answer
                    else LabelMeans.USER_ASSIGNED,
                )
        if project is not None:
            task.project = project.strip() or None

        if clear_due:
            task.due_date = None
            task.due_time = None
            task.due_raw = None
            task.due_resolution = DateResolution.NONE
        elif due_date is not None or due_time is not None:
            if due_date is not None:
                task.due_date = due_date
            if due_time is not None:
                task.due_time = due_time
            # A date the user set themselves is confident by definition, and
            # clears any "needs clarification" flag.
            task.due_resolution = DateResolution.CONFIDENT
            task.due_raw = None

        if duration_min is not None:
            task.duration_min = duration_min

        if status is not None and status is not task.status:
            task.status = status
            task.completed_at = (
                utc_now() if status is TaskStatus.DONE else None
            )

        # Marks this task as user-owned so re-extraction stops overwriting it.
        task.edited = True
        task.touch()
        await self._tasks.put(task)
        log_event(logger, "task.updated", task_id=task_id, status=task.status.value)
        return task

    async def delete_for_session(self, session_id: str) -> int:
        """Remove this session's contribution to tasks.

        Mirrors memory: a task only this conversation produced is deleted; one
        several conversations support survives with this session detached. So
        does one the user typed in, whatever mentioned it later.
        """
        removed = 0
        for task in await self._tasks.list():
            if session_id not in task.source_session_ids:
                continue
            if len(task.source_session_ids) == 1 and not task.by_hand:
                await self._tasks.delete(task.id)
                removed += 1
                continue
            task.source_session_ids = [
                value for value in task.source_session_ids if value != session_id
            ]
            task.touch()
            await self._tasks.put(task)
        return removed
