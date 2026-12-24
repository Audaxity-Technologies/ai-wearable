"""When the user says who spoke, everything built on that line follows.

A line's speaker decides whose promise it holds. Correcting only the line
left the task, its reminder and the memory still saying the old thing, so
the correction looked done and changed nothing that mattered.

`set_speaker` relabels the line - and, when the voice had a number
("Speaker 2"), every line of that voice in the conversation, because saying
who one line was says who that voice is. `refile` then decides again whose
each item is and brings tasks, waiting reminders and memory into line.

What the user settled by hand is never touched: a task whose owner they
chose, a reminder they approved or edited.
"""

from __future__ import annotations

from app.core.logging import get_logger, log_event
from app.core.text import normalise
from app.models.actions import Action, ActionStatus, ActionType
from app.models.analysis import AnalysisItem, ConversationAnalysis
from app.models.domain import Segment, Session
from app.models.tasks import Task
from app.models.utterances import Utterance
from app.repositories.base import Repository
from app.services.actions import ActionEngine, is_offered, reason_for
from app.services.attribution import OwnerEvidence, attribute
from app.services.memory import MemoryService
from app.services.people import PersonService
from app.services.voice.speakers import transcript_lines, voice_number

logger = get_logger(__name__)


class CorrectionService:
    def __init__(
        self,
        *,
        sessions: Repository[Session],
        segments: Repository[Segment],
        analyses: Repository[ConversationAnalysis],
        utterances: Repository[Utterance],
        tasks: Repository[Task],
        actions: Repository[Action],
        engine: ActionEngine,
        memory: MemoryService,
        people: PersonService,
    ) -> None:
        self._sessions = sessions
        self._segments = segments
        self._analyses = analyses
        self._utterances = utterances
        self._tasks = tasks
        self._actions = actions
        self._engine = engine
        self._memory = memory
        self._people = people

    async def set_speaker(self, row: Utterance, speaker: str) -> int:
        """Relabel this line, or its whole voice. Returns lines changed."""
        before = row.speaker_person_id
        whole_voice = voice_number(before) > 0
        changed = 0
        for line in await self._utterances.list(session_id=row.session_id):
            if line.id == row.id or (whole_voice and line.speaker_person_id == before):
                line.speaker_person_id = speaker
                line.touch()
                await self._utterances.put(line)
                changed += 1
        for segment in await self._segments.list(session_id=row.session_id):
            touched = False
            for span in segment.spans:
                this_line = (
                    segment.id == row.segment_id
                    and abs(span.start_s - row.offset_start_s) < 0.01
                    and span.text.strip() == row.text
                )
                if this_line or (whole_voice and span.speaker == before):
                    span.speaker, span.speaker_score = speaker, None
                    touched = True
            if touched:
                segment.touch()
                await self._segments.put(segment)
        await self.refile(row.session_id)
        return changed

    async def refile(self, session_id: str) -> None:
        """Decide again whose each item of this conversation is."""
        session = await self._sessions.get(session_id)
        analysis = await self._analyses.get(session_id)
        if session is None:
            return
        segments = sorted(
            await self._segments.list(session_id=session_id), key=lambda s: s.seq
        )
        names = {
            p.id: p.canonical_name
            for p in await self._people.list_people(session.user_id)
        }
        session.transcript = (
            transcript_lines(segments, names.get) or session.transcript
        )
        session.touch()
        await self._sessions.put(session)
        if analysis is None or analysis.degraded:
            return

        attribute(analysis, session)
        await self._analyses.put(analysis)
        me = await self._people.self_names(session.user_id)

        tasks: list[Task] = []
        for task in await self._tasks.list(user_id=session.user_id):
            if session_id not in task.source_session_ids:
                continue
            tasks.append(task)
            item = self._item_of(task.source_quotes, task.title, analysis)
            if (
                item is None
                or not task.is_open
                or OwnerEvidence(task.owner_evidence).is_authoritative
                or task.source_session_ids[0] != session_id
            ):
                continue
            task.owner = item.owner
            task.owner_evidence = item.owner_evidence or "unknown"
            task.owner_candidates = list(item.owner_candidates)
            task.said_by = item.said_by
            person = await self._people.resolve_or_create(
                session.user_id, item.owner, session_id=session_id
            )
            task.owner_person_id = person.id if person else None
            task.touch()
            await self._tasks.put(task)

        # What each line says it became. A task the user settled wins.
        owners = {normalise(i.title): i.owner for i in analysis.items}
        owners |= {
            normalise(t.title): t.owner
            for t in tasks
            if OwnerEvidence(t.owner_evidence).is_authoritative
        }
        await self._relabel_lines(session_id, owners)
        await self._refile_actions(session, analysis, tasks, me)
        await self._memory.reattribute(session, analysis)
        log_event(logger, "correction.refiled", session_id=session_id, tasks=len(tasks))

    async def _relabel_lines(self, session_id: str, owners: dict[str, str]) -> None:
        for line in await self._utterances.list(session_id=session_id):
            owner = owners.get(normalise(line.item_title or ""))
            if owner and owner != line.item_owner:
                line.item_owner = owner
                line.touch()
                await self._utterances.put(line)

    async def _refile_actions(
        self,
        session: Session,
        analysis: ConversationAnalysis,
        tasks: list[Task],
        me: list[str],
    ) -> None:
        settled = {
            t.id: t for t in tasks
            if OwnerEvidence(t.owner_evidence).is_authoritative
        }
        for action in await self._actions.list(
            user_id=session.user_id, source_session_id=session.id
        ):
            if (
                action.status is not ActionStatus.PROPOSED
                or action.type is ActionType.MESSAGE
                or action.task_id in settled
            ):
                continue
            item = self._item_of([action.source_quote], action.title, analysis)
            if item is None:
                continue
            if not is_offered(item.owner, me):
                # Never decided by the user, so nothing of theirs is lost.
                await self._actions.delete(action.id)
                continue
            action.payload["owner"] = item.owner
            if action.payload.get("kind") != "reschedule":
                action.reason = reason_for(item, me)
            action.touch()
            await self._actions.put(action)
        # What has just turned out to be the user's may deserve a reminder -
        # unless they have already dealt with that task themselves.
        dealt_with = [t for t in tasks if t.id in settled or not t.is_open]
        open_items = [
            item
            for item in analysis.items
            if not any(
                self._item_of(t.source_quotes, t.title, analysis) is item
                for t in dealt_with
            )
        ]
        await self._engine.propose_from_analysis(
            session, analysis.model_copy(update={"items": open_items}), tasks
        )

    async def owner_settled(self, task: Task) -> None:
        """The user said whose a task is: its waiting reminder follows."""
        for session_id in task.source_session_ids:
            await self._relabel_lines(session_id, {normalise(task.title): task.owner})
        me = await self._people.self_names(task.user_id)
        for action in await self._actions.list(user_id=task.user_id):
            if (
                action.task_id != task.id
                or action.status is not ActionStatus.PROPOSED
                or action.type is ActionType.MESSAGE
            ):
                continue
            if not is_offered(task.owner, me):
                await self._actions.delete(action.id)
                continue
            action.payload["owner"] = task.owner
            if action.payload.get("kind") != "reschedule":
                action.reason = "You said this one is yours."
            action.touch()
            await self._actions.put(action)

    @staticmethod
    def _item_of(
        quotes: list[str], title: str, analysis: ConversationAnalysis
    ) -> AnalysisItem | None:
        """The extracted item a task or action came from: by its sentence,
        and by its title when one sentence held two things."""
        wanted = {normalise(q) for q in quotes if q}
        found = [i for i in analysis.items if normalise(i.source_quote) in wanted]
        return next(
            (i for i in found if normalise(i.title) == normalise(title)),
            found[0] if len(found) == 1 else None,
        )
