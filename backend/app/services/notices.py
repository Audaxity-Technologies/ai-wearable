"""Notifications the phone collects itself.

Pushing to Android goes through Firebase, which needs a project only the
owner can create. Without one, every notification this server sent went
nowhere. So anything that could not be pushed is kept here for two days, and
the app's background job asks "anything since last time?" and shows it.

Not a history: a notice whose conversation was deleted is not handed out, and
old ones are removed as they are read.
"""

from __future__ import annotations

import datetime as dt

from pydantic import BaseModel, Field

from app.core.time_utils import utc_now
from app.models.domain import Session, StoredModel
from app.repositories.base import Repository
from app.services.overlaps import Span

KEEP = dt.timedelta(days=2)
#: "Start recording now?" two hours late is worse than never.
WAKE_LASTS = dt.timedelta(minutes=20)
#: More than this at once is noise; the newest are the useful ones.
MAX_AT_ONCE = 5


class Notice(StoredModel):
    user_id: str
    kind: str
    title: str
    body: str
    route: str = "/"
    session_id: str | None = None
    #: When the new things are, for the phone to hold against its calendar.
    times: list[Span] = Field(default_factory=list)


class NoticeList(BaseModel):
    notices: list[Notice] = Field(default_factory=list)
    #: Send back as `after` next time.
    cursor: dt.datetime


class NoticeService:
    def __init__(
        self, *, notices: Repository[Notice], sessions: Repository[Session]
    ) -> None:
        self._notices = notices
        self._sessions = sessions

    async def add(self, notice: Notice) -> None:
        await self._notices.put(notice)

    async def since(self, user_id: str, after: dt.datetime | None) -> NoticeList:
        """Newer than `after`, oldest first. With no `after` there is nothing
        to show: a phone connecting for the first time gets no backlog."""
        now = utc_now()
        if after is None:
            return NoticeList(cursor=now)
        if after.tzinfo is None:
            after = after.replace(tzinfo=dt.UTC)
        fresh: list[Notice] = []
        for notice in await self._notices.list(user_id=user_id):
            if notice.created_at < now - KEEP:
                await self._notices.delete(notice.id)
            elif notice.kind == "wake_request" and notice.created_at < now - WAKE_LASTS:
                continue
            elif notice.created_at > after and (
                notice.session_id is None
                or await self._sessions.get(notice.session_id) is not None
            ):
                fresh.append(notice)
        fresh.sort(key=lambda n: n.created_at)
        cursor = fresh[-1].created_at if fresh else after
        return NoticeList(notices=fresh[-MAX_AT_ONCE:], cursor=cursor)
