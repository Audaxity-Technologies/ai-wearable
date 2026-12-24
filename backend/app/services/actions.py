"""Action engine: conversations become *proposed* actions.

This module prepares work and stops. It never executes anything, and it has no
access to an executor - that separation is deliberate, so a bug here cannot
send an email. Execution lives in `services/approval.py` and only runs after
explicit user approval.

Action type is chosen deterministically from what the conversation actually
established:

- a confident date **and** a time  -> calendar event (something happens at a moment)
- a confident date, no time        -> reminder
- an ambiguous date                -> reminder flagged `needs_clarification`
- no date at all                   -> plain task

`EMAIL_DRAFT` is defined but never proposed in phase 5: drafting a body needs
an LLM call and sending needs Gmail, both of which belong to phase 10.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Collection

from app.core.logging import get_logger, log_event
from app.core.text import normalise
from app.models.actions import Action, ActionStatus, ActionType
from app.models.analysis import (
    ACTIONABLE_ACTS,
    AnalysisItem,
    ConversationAnalysis,
    DateResolution,
    SpeechAct,
)
from app.models.domain import Session
from app.services.attribution import OwnerEvidence, attribute
from app.services.loops import LoopSide, classify
from app.services.voice.speakers import OTHER_LABEL, YOU_LABEL, is_unnamed
from app.models.tasks import Task
from app.repositories.base import Repository
from app.services.people import PersonService

logger = get_logger(__name__)

#: An action already in one of these states must not be proposed again.
LIVE_STATUSES = frozenset(
    {
        ActionStatus.PROPOSED,
        ActionStatus.APPROVED,
        ActionStatus.EXECUTING,
        ActionStatus.EXECUTED,
    }
)

MIN_ACTION_CONFIDENCE = 0.4


def _day(date: dt.date) -> str:
    """"Sat, 26 Dec": how a date is said on an approval card."""
    return f"{date:%a}, {date.day} {date:%b}"


def is_offered(owner: str, me: Collection[str]) -> bool:
    """Whether a reminder for this may be put to the user.

    Not when it is somebody else's to do: their promises are kept under
    Others, where they can be chased. Without the user's own names a named
    owner could still be the user, so only a voice known not to be theirs
    rules it out.
    """
    if owner == OTHER_LABEL:
        return False
    return not me or classify(owner, list(me)) is not LoopSide.THEIRS


def reason_for(item: AnalysisItem, me: Collection[str]) -> str:
    """Why this is here, said to the person reading it.

    The card already shows the day, the time and the sentence, so this
    says only whose promise it was: the one thing they cannot see. When
    that is not known it says so and asks, instead of telling the user they
    promised something they may never have said.
    """
    side = classify(item.owner, list(me))
    mine = side is LoopSide.MINE
    asking = item.owner_evidence == OwnerEvidence.UNRESOLVED_SPEAKER
    if item.act is SpeechAct.COMMITMENT:
        if side is LoopSide.SHARED:
            return "You all said you would do this."
        if side is LoopSide.UNATTRIBUTED:
            return "Someone said they would do this." + (
                " Is it yours?" if asking else ""
            )
        who = "You" if mine else item.owner
        return f"{who} said {'you' if mine else 'they'} would do this."
    if item.act is SpeechAct.ASSIGNMENT:
        if mine and item.said_by and item.said_by != YOU_LABEL:
            who = "Someone" if is_unnamed(item.said_by) else item.said_by
            return f"{who} asked you to do this."
        if side is LoopSide.UNATTRIBUTED:
            return "Someone was asked to do this." + (
                " Is it yours?" if asking else ""
            )
        if side is LoopSide.SHARED:
            return "You were all asked to do this."
        return f"{'You were' if mine else f'{item.owner} was'} asked to do this."
    if side is LoopSide.UNATTRIBUTED and asking:
        return "Someone said this needs doing. Is it yours?"
    return "This came up as something that needs doing."


def action_dedupe_key(action_type: ActionType, title: str, owner: str) -> str:
    return f"{action_type.value}|{normalise(title)}|{normalise(owner)}"


class ActionEngine:
    def __init__(
        self,
        *,
        actions: Repository[Action],
        people: PersonService | None = None,
    ) -> None:
        self._actions = actions
        self._people = people

    async def propose_from_analysis(
        self,
        session: Session,
        analysis: ConversationAnalysis,
        tasks: list[Task],
    ) -> list[Action]:
        if analysis.degraded:
            return []

        if any(item.owner_evidence is None for item in analysis.items):
            attribute(analysis, session)
        me = (
            await self._people.self_names(session.user_id)
            if self._people is not None
            else []
        )
        existing = await self._actions.list(user_id=session.user_id)
        live_keys = {
            action.dedupe_key
            for action in existing
            if action.dedupe_key and action.status in LIVE_STATUSES
        }
        # Rejected actions are not re-proposed either: the user already said
        # no, and asking again every time the topic comes up is nagging.
        rejected_keys = {
            action.dedupe_key
            for action in existing
            if action.dedupe_key and action.status is ActionStatus.REJECTED
        }

        tasks_by_key = {task.dedupe_key: task for task in tasks}
        proposed: list[Action] = []

        for item in analysis.items:
            if item.act not in ACTIONABLE_ACTS:
                continue
            if item.confidence < MIN_ACTION_CONFIDENCE:
                continue

            if not is_offered(item.owner, me):
                continue

            action_type = self._action_type(item)

            # An approval is for something that LEAVES the app. A `TASK`
            # action has no date, so there is nothing to schedule and
            # nothing to fire; approving one runs `LocalTaskExecutor`,
            # which looks up the task `create_from_analysis` already made
            # a moment earlier and replies "Task confirmed". The card asks
            # permission for something that has already happened.
            #
            # Measured on six days of real use: 14 of 37 approvals were
            # this kind, and the user rejected 9 of them - 56% of every
            # rejection in the store. At roughly one approval per minute
            # of speech, a day of real wear would have produced hundreds,
            # and a queue nobody can finish is a queue nobody reads, which
            # costs the approvals that DO matter.
            #
            # The item is not lost: it is in the task list either way,
            # where it can be given a date and acted on deliberately.
            if action_type is ActionType.TASK:
                continue

            # The model's own word for the owner, so that learning who it was
            # later does not make the same reminder look like a new one.
            key = action_dedupe_key(
                action_type, item.title, item.raw_owner or item.owner
            )
            if key in live_keys or key in rejected_keys:
                continue

            action = self._build(
                item, session, action_type, key, tasks_by_key, me
            )
            await self._actions.put(action)
            live_keys.add(key)
            proposed.append(action)

        if proposed:
            log_event(
                logger,
                "actions.proposed",
                session_id=session.id,
                count=len(proposed),
                types=sorted({a.type.value for a in proposed}),
                needs_clarification=sum(
                    1 for a in proposed if a.needs_clarification
                ),
            )
        return proposed

    async def propose_moves(
        self, session: Session, moves: list[tuple[Task, AnalysisItem]]
    ) -> list[Action]:
        """An approval for each task a conversation moved to a new date.

        A `TASK` action pointing at the task, carrying the new date:
        approving it runs `LocalTaskExecutor`, which moves the task's date.
        `kind=reschedule` lets the app label it as a date change; an older
        app still reads the reason, which says what moved and from when.
        """
        if not moves:
            return []
        existing = await self._actions.list(user_id=session.user_id)
        taken = {
            action.dedupe_key
            for action in existing
            if action.dedupe_key
            and (
                action.status in LIVE_STATUSES
                or action.status is ActionStatus.REJECTED
            )
        }
        proposed: list[Action] = []
        for task, item in moves:
            assert item.due.date is not None
            key = f"move|{task.id}|{item.due.date.isoformat()}"
            if key in taken:
                continue
            payload: dict[str, str] = {
                "kind": "reschedule",
                "owner": task.owner,
                "act": task.act.value,
                "date": item.due.date.isoformat(),
                "tz": session.tz,
            }
            if item.due.time:
                payload["time"] = item.due.time.strftime("%H:%M")
            if task.due_date:
                payload["previous_date"] = task.due_date.isoformat()
            was = (
                f" It was due {_day(task.due_date)}."
                if task.due_date
                else ""
            )
            action = Action(
                user_id=session.user_id,
                type=ActionType.TASK,
                title=task.title,
                reason=f"A later conversation moved this to {_day(item.due.date)}.{was}",
                payload=payload,
                source_session_id=session.id,
                source_quote=item.source_quote,
                task_id=task.id,
                project=task.project,
                dedupe_key=key,
            )
            await self._actions.put(action)
            taken.add(key)
            proposed.append(action)
        if proposed:
            log_event(
                logger,
                "actions.moves_proposed",
                session_id=session.id,
                count=len(proposed),
            )
        return proposed

    @staticmethod
    def _action_type(item: AnalysisItem) -> ActionType:
        if item.due.resolution is DateResolution.CONFIDENT and item.due.date:
            if item.due.time is not None:
                return ActionType.CALENDAR_EVENT
            return ActionType.REMINDER
        if item.due.resolution is DateResolution.AMBIGUOUS:
            return ActionType.REMINDER
        return ActionType.TASK

    def _build(
        self,
        item: AnalysisItem,
        session: Session,
        action_type: ActionType,
        key: str,
        tasks_by_key: dict[str, Task],
        me: Collection[str],
    ) -> Action:
        from app.services.tasks import task_dedupe_key

        task = tasks_by_key.get(
            task_dedupe_key(item.title, item.owner, item.project)
        ) or next(
            # Its task may be filed under other words: said again, or its
            # owner settled since.
            (
                task
                for task in tasks_by_key.values()
                if item.source_quote in task.source_quotes
                and normalise(task.title) == normalise(item.title)
            ),
            None,
        )

        payload: dict[str, str] = {"owner": item.owner, "act": item.act.value}
        if item.project:
            payload["project"] = item.project
        if item.due.date:
            payload["date"] = item.due.date.isoformat()
        if item.due.time:
            payload["time"] = item.due.time.strftime("%H:%M")
        if item.due.raw:
            payload["due_raw"] = item.due.raw
        payload["tz"] = session.tz

        return Action(
            user_id=session.user_id,
            type=action_type,
            title=item.title,
            reason=reason_for(item, me),
            payload=payload,
            source_session_id=session.id,
            source_quote=item.source_quote,
            task_id=task.id if task else None,
            project=item.project,
            needs_clarification=(
                item.due.resolution is DateResolution.AMBIGUOUS
            ),
            dedupe_key=key,
        )
