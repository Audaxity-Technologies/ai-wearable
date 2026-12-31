"""Approval workflow.

The guarantees this module is responsible for:

- **Nothing executes without explicit approval.** Execution is reachable only
  through `approve()`, and the action state machine permits `EXECUTING` only
  from `APPROVED`.
- **Nothing executes twice.** Each action has a lock and an idempotency key
  minted at approval. Approving an already-executed action returns the
  original result instead of running it again, so a double-tap or a retried
  HTTP request is harmless.
- **A set reminder can be taken back.** `remove()` is the one way out of
  "executed", for the user only, and only for what sits on their own phone.
- **Rejections stick.** A rejected action is terminal, and the action engine
  will not re-propose it from a later conversation.
- **Edits are only possible before a decision**, and an edited action records
  that it was edited.
"""

from __future__ import annotations

import asyncio
import datetime as dt
from collections import defaultdict

from app.core.errors import ConflictError, NotFoundError, ValidationError
from app.core.ids import new_id
from app.core.logging import get_logger, log_event
from app.core.time_utils import utc_now, zone_of
from app.models.analysis import OWNER_SELF, OWNER_UNKNOWN, DateResolution
from app.models.actions import (
    Action,
    ActionStatus,
    ActionType,
    CarryState,
    assert_transition,
)
from app.repositories.base import Repository
from app.services.tasks import TaskService
from app.services.executors import ActionExecutor, ExecutionError

logger = get_logger(__name__)


#: Types the phone turns into an alarm, a reminder or a calendar entry.
PHONE_CARRIES = frozenset(
    {ActionType.REMINDER, ActionType.CALENDAR_EVENT, ActionType.TASK}
)


class ApprovalService:
    def __init__(
        self,
        *,
        actions: Repository[Action],
        executors: dict[ActionType, ActionExecutor],
        tasks: TaskService | None = None,
    ) -> None:
        self._tasks = tasks
        self._actions = actions
        self._executors = executors
        self._locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    # --- reading ----------------------------------------------------------

    async def get(self, action_id: str, *, user_id: str | None = None) -> Action:
        """`user_id` limits it to that person's own. Somebody else's action is
        "not found", so an id says nothing about whether it exists."""
        action = await self._actions.get(action_id)
        if action is None or (user_id is not None and action.user_id != user_id):
            raise NotFoundError(f"Action not found: {action_id}")
        return action

    async def list_actions(
        self,
        *,
        user_id: str | None = None,
        status: ActionStatus | None = None,
        session_id: str | None = None,
    ) -> list[Action]:
        filters: dict[str, object] = {}
        if user_id:
            filters["user_id"] = user_id
        if status:
            filters["status"] = status
        if session_id:
            filters["source_session_id"] = session_id
        actions = await self._actions.list(**filters)
        return sorted(actions, key=lambda a: a.created_at, reverse=True)

    async def list_pending(self, *, user_id: str | None = None) -> list[Action]:
        return await self.list_actions(
            user_id=user_id, status=ActionStatus.PROPOSED
        )

    # --- decisions --------------------------------------------------------

    async def edit(
        self,
        action_id: str,
        *,
        title: str | None = None,
        date: dt.date | None = None,
        time: dt.time | None = None,
        action_type: ActionType | None = None,
        message: str | None = None,
        user_id: str | None = None,
    ) -> Action:
        """Amend a proposed action before deciding on it."""
        async with self._locks[action_id]:
            action = await self.get(action_id, user_id=user_id)
            if not action.is_editable:
                raise ConflictError(
                    f"Action is {action.status.value} and can no longer be edited"
                )

            if title is not None:
                if not title.strip():
                    raise ValidationError("title must not be blank")
                action.title = title.strip()
            if message is not None:
                if action.type is not ActionType.MESSAGE:
                    raise ValidationError("only a drafted message has text to edit")
                if not message.strip():
                    raise ValidationError("message must not be blank")
                action.payload["message"] = message.strip()
            if date is not None:
                action.payload["date"] = date.isoformat()
                # A date the user set is theirs: it no longer needs confirming.
                action.needs_clarification = False
                action.payload.pop("due_raw", None)
            if time is not None:
                action.payload["time"] = time.strftime("%H:%M")

            if action_type is not None:
                action.type = action_type
            elif date is not None or time is not None:
                # Adding a date to a plain task means "remind me then", and
                # adding a time means "put it in the calendar". Without this
                # the executor would quietly discard the detail the user just
                # supplied.
                action.type = self._type_for(action.payload, action.type)

            action.edited = True
            action.edited_at = utc_now()
            action.record("edited", at=action.edited_at)
            action.touch()
            await self._actions.put(action)

        if date is not None:
            await self._move_task(action, date, time)
        log_event(logger, "action.edited", action_id=action_id)
        return action

    async def _move_task(
        self, action: Action, date: dt.date, time: dt.time | None
    ) -> None:
        """The task behind it takes the date they just settled.

        Otherwise Tasks goes on saying "date unclear" about something they
        answered in Approvals. One case is left alone: a deadline that was
        certain and has gone by. A reminder for tomorrow does not make it
        any less late.
        """
        if self._tasks is None or not action.task_id:
            return
        try:
            task = await self._tasks.get(action.task_id)
        except NotFoundError:
            return
        missed = (
            task.due_date is not None
            and task.due_resolution is DateResolution.CONFIDENT
            and task.due_date < date
            and task.due_date < utc_now().astimezone(
                zone_of(action.payload.get("tz", "UTC"))
            ).date()
        )
        if task.user_id == action.user_id and task.is_open and not missed:
            await self._tasks.update(task.id, due_date=date, due_time=time)

    @staticmethod
    def _type_for(payload: dict[str, str], current: ActionType) -> ActionType:
        """Re-derive the action type after a user edit adds date/time detail.

        Mirrors the action engine's rule. Anything written to a person is
        never re-derived.
        """
        if current in (ActionType.EMAIL_DRAFT, ActionType.MESSAGE):
            return current
        if payload.get("date") and payload.get("time"):
            return ActionType.CALENDAR_EVENT
        if payload.get("date"):
            return ActionType.REMINDER
        return current

    async def reject(
        self, action_id: str, *, reason: str | None = None, user_id: str | None = None
    ) -> Action:
        async with self._locks[action_id]:
            action = await self.get(action_id, user_id=user_id)
            if action.status is ActionStatus.REJECTED:
                return action  # idempotent
            assert_transition(action.status, ActionStatus.REJECTED)

            now = utc_now()
            action.status = ActionStatus.REJECTED
            action.decided_at = now
            action.rejection_reason = reason
            action.record("rejected", reason, at=now)
            action.touch()
            await self._actions.put(action)

        log_event(logger, "action.rejected", action_id=action_id)
        return action

    async def remove(self, action_id: str, *, user_id: str) -> Action:
        """Take back a reminder or calendar entry that was already set.

        Only for one with no task behind it, as those asked for in Live are:
        with a task, the task is what is removed and the rest follows. A sent
        message cannot be unsent, so nothing else may leave "executed", which
        is why this is a method of its own and not a wider state machine.

        Entries on the phone are the phone's to delete, once this has answered.
        One written to a connected Google calendar is not deleted; nobody can
        connect one yet, and this is where it belongs when they can.

        It ends as rejected: every reader already leaves those out, and the
        same thing asked for again is then offered again.
        """
        async with self._locks[action_id]:
            action = await self.get(action_id, user_id=user_id)
            if action.status is ActionStatus.REJECTED:
                return action  # idempotent
            if (
                action.status is not ActionStatus.EXECUTED
                or action.type not in (ActionType.REMINDER, ActionType.CALENDAR_EVENT)
                or action.task_id
            ):
                raise ConflictError("Only a reminder that was set can be removed.")
            now = utc_now()
            action.status = ActionStatus.REJECTED
            action.rejection_reason = "Removed by you"
            action.record("removed", None, at=now)
            action.touch()
            await self._actions.put(action)

        log_event(logger, "action.removed", action_id=action_id)
        return action

    async def withdraw_for_task(self, task_id: str, *, user_id: str) -> int:
        """Drop what is still waiting for approval about a removed task.

        Without this, removing "Call Rohan" would leave "Remind you to call
        Rohan" asking for a decision that has just been made.
        """
        waiting = [
            action
            for action in await self.list_pending(user_id=user_id)
            if action.task_id == task_id
        ]
        for action in waiting:
            await self.reject(action.id, reason="Task removed", user_id=user_id)
        return len(waiting)

    async def approve(
        self, action_id: str, *, user_id: str | None = None, spoken: str | None = None
    ) -> Action:
        """Approve and execute. Safe to call more than once.

        `spoken` is what the user said, when the yes was aloud. It is kept in
        the history, and the phone is left something to carry out.

        The lock is held across approval *and* execution, so two concurrent
        approvals cannot both reach the executor.
        """
        async with self._locks[action_id]:
            action = await self.get(action_id, user_id=user_id)

            if action.status is ActionStatus.EXECUTED:
                # Already done. Return the original outcome untouched.
                return action
            if action.status in (ActionStatus.APPROVED, ActionStatus.EXECUTING):
                return action
            if action.status is ActionStatus.REJECTED:
                raise ConflictError(
                    "Action was rejected and cannot be approved; "
                    "it would have to be proposed again."
                )

            now = utc_now()
            assert_transition(action.status, ActionStatus.APPROVED)
            action.status = ActionStatus.APPROVED
            action.decided_at = now
            action.idempotency_key = action.idempotency_key or new_id()
            action.record("approved", f"By voice: {spoken}" if spoken else None, at=now)
            if spoken and action.payload.get("date") and action.type in PHONE_CARRIES:
                action.carry = CarryState.WAITING
            action.touch()
            await self._actions.put(action)
            await self._answered(action)

            return await self._execute(action)

    async def _answered(self, action: Action) -> None:
        """A yes to "Is it yours?" is an answer; Tasks must not ask again."""
        if self._tasks is None or not action.task_id:
            return
        if action.payload.get("owner", OWNER_UNKNOWN) != OWNER_UNKNOWN:
            return
        try:
            task = await self._tasks.get(action.task_id)
            if task.owner == OWNER_UNKNOWN and task.user_id == action.user_id:
                await self._tasks.update(task.id, owner=OWNER_SELF)
        except Exception:  # noqa: BLE001 - never stands in the way of the yes
            logger.warning("could not settle whose task %s is", action.task_id)

    async def _execute(self, action: Action) -> Action:
        """Run an approved action. Caller must hold the action's lock."""
        executor = self._executors.get(action.type)
        now = utc_now()

        assert_transition(action.status, ActionStatus.EXECUTING)
        action.status = ActionStatus.EXECUTING
        action.record("executing", at=now)
        await self._actions.put(action)

        if executor is None:
            return await self._fail(
                action,
                f"No executor for action type {action.type.value!r}. "
                "Email drafting and sending arrive in phase 10.",
            )

        try:
            result = await executor.execute(action)
        except ExecutionError as exc:
            return await self._fail(action, exc.message)
        except Exception as exc:  # pragma: no cover - defensive
            logger.exception("executor crashed for action %s", action.id)
            return await self._fail(action, repr(exc))

        finished = utc_now()
        assert_transition(action.status, ActionStatus.EXECUTED)
        action.status = ActionStatus.EXECUTED
        action.executed_at = finished
        action.execution_result = result
        action.record("executed", result, at=finished)
        action.touch()
        await self._actions.put(action)

        log_event(
            logger,
            "action.executed",
            action_id=action.id,
            action_type=action.type.value,
            idempotency_key=action.idempotency_key,
        )
        return action

    async def _fail(self, action: Action, reason: str) -> Action:
        now = utc_now()
        assert_transition(action.status, ActionStatus.FAILED)
        action.status = ActionStatus.FAILED
        action.execution_result = reason[:500]
        action.record("failed", reason[:500], at=now)
        action.touch()
        await self._actions.put(action)
        log_event(
            logger,
            "action.failed",
            action_id=action.id,
            action_type=action.type.value,
            reason=reason[:200],
        )
        return action

    # --- the phone's half of a spoken yes ---------------------------------

    async def to_carry_out(self, user_id: str) -> list[Action]:
        """Approved aloud and not yet known to be set on the phone."""
        rows = await self._actions.list(user_id=user_id, status=ActionStatus.EXECUTED)
        return sorted(
            (a for a in rows if a.carry in (CarryState.WAITING, CarryState.CLAIMED)),
            key=lambda a: a.executed_at or a.created_at,
        )

    async def claim(self, action_id: str, *, user_id: str, again: bool = False) -> bool:
        """True for the one caller that may do it. `again` is the user saying,
        after a claim that came to nothing, that it was not set."""
        async with self._locks[action_id]:
            action = await self.get(action_id, user_id=user_id)
            allowed = {CarryState.WAITING} | ({CarryState.CLAIMED} if again else set())
            if action.carry not in allowed or action.status is not ActionStatus.EXECUTED:
                return False
            action.carry = CarryState.CLAIMED
            action.carry_claimed_at = utc_now()
            action.touch()
            await self._actions.put(action)
            return True

    async def carried(self, action_id: str, *, user_id: str, result: str) -> Action:
        async with self._locks[action_id]:
            action = await self.get(action_id, user_id=user_id)
            if action.carry is CarryState.CLAIMED:
                action.carry = CarryState.DONE
                action.carry_result = result.strip()[:500]
                action.record("carried_out", action.carry_result, at=utc_now())
                action.touch()
                await self._actions.put(action)
            return action

    # --- maintenance ------------------------------------------------------

    async def delete_for_session(self, session_id: str) -> int:
        """Remove a conversation's actions.

        Executed actions are kept: they are a record of something that already
        happened, and erasing that would misrepresent history. Only undecided
        proposals are removed.
        """
        removed = 0
        for action in await self._actions.list(source_session_id=session_id):
            if action.status in (ActionStatus.EXECUTED, ActionStatus.EXECUTING):
                continue
            await self._actions.delete(action.id)
            removed += 1
        return removed
