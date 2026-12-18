"""Somebody said they would, the day has passed: offer to ask them.

One drafted message per overdue promise, once ever. It waits in approvals
like any other draft and the user sends it, or skips it and is not asked
again. No model is involved: the wording is fixed and the facts are the
task's own.
"""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

from app.core.logging import get_logger, log_event
from app.core.time_utils import utc_now
from app.models.actions import Action, ActionType
from app.models.domain import Session
from app.models.people import Person, is_name
from app.models.tasks import Task, TaskStatus
from app.models.users import User
from app.repositories.base import Repository
from app.services.people import PersonService

logger = get_logger(__name__)

#: A morning with ten of these is one where none get sent.
MAX_A_DAY = 2
#: After this it is not a nudge, it is digging something up.
MAX_AGE_DAYS = 30


class ChasingService:
    def __init__(
        self,
        *,
        tasks: Repository[Task],
        actions: Repository[Action],
        sessions: Repository[Session],
        people: PersonService,
    ) -> None:
        self._tasks = tasks
        self._actions = actions
        self._sessions = sessions
        self._people = people

    async def propose(self, user: User, *, now: dt.datetime | None = None) -> list[Action]:
        me = [n for n in [user.display_name, *await self._people.self_names(user.id)] if n.strip()]
        if not me:
            return []  # Cannot tell their promises from the user's own.
        today = self._today(user.tz, now)
        asked = {a.dedupe_key for a in await self._actions.list(user_id=user.id)}

        late = [
            task
            for task in await self._tasks.list(user_id=user.id, status=TaskStatus.PENDING)
            if task.is_overdue(today)
            and (today - task.due_date).days <= MAX_AGE_DAYS
            and f"chase:{task.id}" not in asked
            and task.source_session_ids
            and is_name(task.owner)
            and not self._is_me(task.owner, me)
        ]
        late.sort(key=lambda t: t.due_date, reverse=True)

        proposed: list[Action] = []
        for task in late:
            if len(proposed) == MAX_A_DAY:
                break
            if await self._sessions.get(task.source_session_ids[-1]) is None:
                continue
            action = self._build(task, today)
            await self._actions.put(action)
            proposed.append(action)
        if proposed:
            log_event(logger, "chasing.proposed", user_id=user.id, count=len(proposed))
        return proposed

    @staticmethod
    def _today(tz: str, now: dt.datetime | None) -> dt.date:
        try:
            zone = ZoneInfo(tz or "UTC")
        except Exception:  # noqa: BLE001 - a bad zone falls back
            zone = ZoneInfo("UTC")
        return (now or utc_now()).astimezone(zone).date()

    @staticmethod
    def _is_me(name: str, me: list[str]) -> bool:
        return any(Person(user_id="", canonical_name=m).matches(name) for m in me)

    @staticmethod
    def _build(task: Task, today: dt.date) -> Action:
        days = (today - task.due_date).days
        what = task.title[:1].lower() + task.title[1:]
        return Action(
            user_id=task.user_id,
            type=ActionType.MESSAGE,
            title=f"Nudge {task.owner}",
            reason=(
                f"This was due from {task.owner} on {task.due_date:%A %d %B}, "
                f"{days} day{'' if days == 1 else 's'} ago."
            ),
            payload={
                "to": task.owner,
                "message": (
                    f"Hi {task.owner.split()[0]}, just checking on this one: "
                    f"{what}. Is it still on track?"
                ),
                "tz": task.tz,
            },
            source_session_id=task.source_session_ids[-1],
            source_quote=task.source_quotes[-1] if task.source_quotes else task.title,
            project=task.project,
            dedupe_key=f"chase:{task.id}",
        )
