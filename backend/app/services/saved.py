"""Saving shared material, and not saving it twice.

Deliberately thin. There is no extraction here and no model call: a link
someone sent is kept as it arrived, and anything clever done with it later
is a separate decision made against the stored original.

## The one piece of judgement: re-sharing

People share the same link twice constantly - once to themselves, once in
a reply, once again a week later when it comes up. The first two are the
same act and the third is not, so a repeat of the same URL on the same
local day updates the existing row instead of making another, and the same
link next week is a new save.

That window is a day rather than "ever", because re-sharing something a
month on is a real signal that it came back up, and collapsing it would
lose the only thing that made it interesting.
"""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

from app.core.logging import get_logger, log_event
from app.core.time_utils import utc_now, validate_timezone
from app.models.saved import SavedItem, SavedKind, classify, find_url
from app.repositories.base import Repository

logger = get_logger(__name__)


class SavedService:
    def __init__(self, *, items: Repository[SavedItem]) -> None:
        self._items = items

    async def save(
        self,
        text: str,
        *,
        user_id: str,
        tz: str = "UTC",
        title: str | None = None,
        source_app: str | None = None,
        note: str = "",
        saved_at: dt.datetime | None = None,
    ) -> SavedItem:
        when = saved_at or utc_now()
        url = find_url(text)

        existing = await self._same_thing_today(
            user_id, url=url, text=text, when=when, tz=tz
        )
        if existing is not None:
            # A re-share on the same day is the same act. Anything the
            # user added the second time is kept, because the note is the
            # part they wrote rather than the part they forwarded.
            changed = False
            if note and note not in existing.note:
                existing.note = f"{existing.note}\n{note}".strip()
                changed = True
            if title and not existing.title:
                existing.title = title
                changed = True
            if changed:
                existing.touch()
                await self._items.put(existing)
            return existing

        item = SavedItem(
            user_id=user_id,
            kind=classify(text),
            text=text,
            url=url,
            title=(title or "").strip() or None,
            source_app=(source_app or "").strip() or None,
            note=note.strip(),
            saved_at=when,
        )
        await self._items.put(item)
        log_event(
            logger,
            "saved.created",
            user_id=user_id,
            kind=item.kind.value,
            # The length only, never the content: this is the user's
            # material and the log is not the place for it.
            chars=len(item.text),
            has_url=item.url is not None,
            source_app=item.source_app,
        )
        return item

    async def list_items(
        self,
        *,
        user_id: str,
        limit: int = 100,
        since: dt.datetime | None = None,
        until: dt.datetime | None = None,
    ) -> tuple[list[SavedItem], int]:
        rows = await self._items.list(user_id=user_id)
        if since is not None:
            rows = [row for row in rows if row.saved_at >= since]
        if until is not None:
            rows = [row for row in rows if row.saved_at < until]
        rows.sort(key=lambda row: row.saved_at, reverse=True)
        return rows[:limit], len(rows)

    async def get(self, item_id: str, *, user_id: str) -> SavedItem | None:
        item = await self._items.get(item_id)
        if item is None or item.user_id != user_id:
            # Reported as missing rather than forbidden: a 403 would
            # confirm the id exists, which is itself a leak.
            return None
        return item

    async def delete(self, item_id: str, *, user_id: str) -> bool:
        if await self.get(item_id, user_id=user_id) is None:
            return False
        return await self._items.delete(item_id)

    # --- internals --------------------------------------------------------

    async def _same_thing_today(
        self,
        user_id: str,
        *,
        url: str | None,
        text: str,
        when: dt.datetime,
        tz: str,
    ) -> SavedItem | None:
        zone = ZoneInfo(validate_timezone(tz))
        today = when.astimezone(zone).date()

        for row in await self._items.list(user_id=user_id):
            if row.saved_at.astimezone(zone).date() != today:
                continue
            # A link is identified by its URL, because the surrounding
            # text differs every time it is forwarded. Plain text has no
            # such handle, so it must match exactly.
            if url is not None and row.url == url:
                return row
            if url is None and row.url is None and row.text == text.strip():
                return row
        return None


def kind_label(kind: SavedKind) -> str:
    return "link" if kind is SavedKind.LINK else "note"
