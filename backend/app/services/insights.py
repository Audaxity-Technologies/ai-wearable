"""Wiring the noticing engine to the store.

`services/noticing` is pure - a ledger and some people go in, a ranked list
comes out - so this is the thin layer that fetches them. Kept separate for
the same reason `build_ledger` is pure: the judgement is the part worth
testing, and it should be testable without a filesystem.
"""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

from app.core.errors import NotFoundError
from app.core.time_utils import utc_now, validate_timezone
from app.models.noticing import MAX_NOTICINGS, NoticingList, PrepBrief
from app.models.people import Person, PersonSummary
from app.models.tasks import Task
from app.models.utterances import Utterance
from app.repositories.base import Repository
from app.services.noticing import build_noticings, build_prep_brief
from app.services.tasks import TaskService

#: Sentences shown on a prep brief. Enough to remember the conversation,
#: not so many that the brief becomes the transcript.
RECENT_LINES = 5


class InsightService:
    def __init__(
        self,
        *,
        tasks: TaskService,
        people: Repository[Person],
        utterances: Repository[Utterance],
        task_records: Repository[Task],
    ) -> None:
        self._tasks = tasks
        self._people = people
        self._utterances = utterances
        self._task_records = task_records

    async def noticings(
        self,
        *,
        user_id: str,
        tz: str = "UTC",
        limit: int = MAX_NOTICINGS,
        now: dt.datetime | None = None,
    ) -> NoticingList:
        moment = (now or utc_now()).astimezone(
            ZoneInfo(validate_timezone(tz))
        )
        ledger = await self._tasks.open_loops(user_id=user_id, tz=tz)
        people = [
            PersonSummary.from_domain(person)
            for person in await self._people.list(user_id=user_id)
        ]
        return build_noticings(ledger, people, now=moment, limit=limit)

    async def prep_brief(
        self,
        person_id: str,
        *,
        user_id: str,
        tz: str = "UTC",
        now: dt.datetime | None = None,
    ) -> PrepBrief:
        person = await self._people.get(person_id)
        if person is None or person.user_id != user_id:
            raise NotFoundError(f"Person not found: {person_id}")

        moment = (now or utc_now()).astimezone(
            ZoneInfo(validate_timezone(tz))
        )
        ledger = await self._tasks.open_loops(user_id=user_id, tz=tz)

        # What you owe THEM, which a task cannot record directly: it stores
        # who will do a thing, never who it was promised to. The
        # conversation is the link - a promise made while this person was
        # there is a promise to them.
        theirs = set(person.source_session_ids)
        related = frozenset(
            task.id
            for task in await self._task_records.list(user_id=user_id)
            if theirs.intersection(task.source_session_ids)
        )

        rows = [
            row
            for row in await self._utterances.list(user_id=user_id)
            if row.session_id in theirs
        ]
        rows.sort(key=lambda row: row.started_at, reverse=True)

        return build_prep_brief(
            PersonSummary.from_domain(person),
            ledger,
            now=moment,
            related_task_ids=related,
            recent=[row.text.strip() for row in rows[:RECENT_LINES]],
        )
