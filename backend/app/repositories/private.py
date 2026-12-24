"""Conversations the user marked private, kept out of everything else.

Search, Ask, Live, the day view, briefings, tasks and memory all read the
same stores. Teaching each of them to skip a private conversation would be
forty decisions, and the one that was forgotten would be the leak. So the
stores themselves leave those rows out, and showing them is the exception
that has to be asked for (`showing_private`).

A row is hidden when any conversation it rests on is private. A task heard in
one private talk and one ordinary one is hidden too: its quotes cannot be
told apart, and hiding too much is the mistake that can be undone.

Only while the lock is on. With no lock there is nothing private about a
separate screen anyone can open.
"""

from __future__ import annotations

import contextlib
from collections.abc import Awaitable, Callable, Iterator
from contextvars import ContextVar
from typing import Any, Generic

from pydantic import BaseModel

from app.repositories.base import ModelT, Repository

#: True for all of them, or the ids of the ones that may be seen.
_showing: ContextVar[bool | frozenset[str]] = ContextVar("showing_private", default=False)

#: Records that copy other conversations' words into places of their own
#: (an old answer's sources), so the whole record is looked through.
DEEP = frozenset({"chat_threads", "experiences", "profile", "routines", "saved", "notices"})


def show_private(on: bool) -> None:
    """For the rest of this request."""
    _showing.set(on)


@contextlib.contextmanager
def showing_private(only: str | None = None) -> Iterator[None]:
    """For work that must see everything (erasing, retention, redaction), or
    with `only`, for work on one conversation that may be a private one."""
    token = _showing.set(True if only is None else frozenset({only}))
    try:
        yield
    finally:
        _showing.reset(token)


def _still_hidden(hidden: frozenset[str]) -> frozenset[str]:
    shown = _showing.get()
    if isinstance(shown, bool):
        return frozenset() if shown else hidden
    return hidden - shown


class PrivateIndex:
    """Which conversations are hidden right now, per user."""

    def __init__(
        self,
        *,
        sessions: Repository[Any],
        lock_on: Callable[[str], Awaitable[bool]],
    ) -> None:
        self._sessions = sessions
        self._lock_on = lock_on
        self._marked: dict[str, frozenset[str]] = {}

    async def marked(self, user_id: str) -> frozenset[str]:
        """Marked private, whether or not the lock is on."""
        if user_id not in self._marked:
            self._marked[user_id] = frozenset(
                s.id for s in await self._sessions.list(user_id=user_id) if s.private
            )
        return self._marked[user_id]

    async def hidden(self, user_id: str | None) -> frozenset[str]:
        if not user_id or not await self._lock_on(user_id):
            return frozenset()
        return await self.marked(user_id)

    async def session_hidden(self, session_id: str) -> bool:
        """For records that carry a conversation's id and no user's."""
        if not _still_hidden(frozenset({session_id})):
            return False
        session = await self._sessions.get(session_id)
        return session is not None and session.private and await self._lock_on(
            session.user_id
        )

    async def mark(self, session: Any, private: bool) -> None:
        """The only way in or out. See `HidingRepository.put`."""
        marked = await self.marked(session.user_id)
        self._marked[session.user_id] = (
            marked | {session.id} if private else marked - {session.id}
        )
        session.private = private
        session.touch()
        await self._sessions.put(session)

    def forget(self, user_id: str) -> None:
        self._marked.pop(user_id, None)

    async def hidden_ids(self) -> frozenset[str]:
        """Every hidden conversation of everyone whose list has been read."""
        out: set[str] = set()
        for user_id, marked in list(self._marked.items()):
            if marked and await self._lock_on(user_id):
                out |= marked
        return frozenset(out)


def _rests_on(row: BaseModel) -> set[str]:
    found = {
        getattr(row, "session_id", None),
        getattr(row, "source_session_id", None),
        *(getattr(row, "source_session_ids", None) or ()),
    }
    return {value for value in found if value}


class HidingRepository(Generic[ModelT]):
    """A repository that leaves private rows out unless they are asked for."""

    def __init__(self, inner: Repository[ModelT], name: str, index: PrivateIndex) -> None:
        self._inner = inner
        self._name = name
        self._index = index

    async def _is_hidden(self, row: ModelT) -> bool:
        user_id = getattr(row, "user_id", None)
        if user_id is None:
            session_id = getattr(row, "session_id", None)
            return bool(session_id) and await self._index.session_hidden(session_id)
        return self._touches(row, await self._index.hidden(user_id))

    def _touches(self, row: ModelT, hidden: frozenset[str]) -> bool:
        hidden = _still_hidden(hidden)
        if not hidden:
            return False
        if self._name == "sessions":
            return getattr(row, "id", None) in hidden
        if self._name == "people":
            # Someone only ever met in private. Anyone else is no secret.
            met = set(getattr(row, "source_session_ids", None) or ())
            return bool(met) and met <= hidden
        if _rests_on(row) & hidden:
            return True
        if self._name in DEEP:
            text = row.model_dump_json()
            return any(session_id in text for session_id in hidden)
        return False

    async def get(self, record_id: str) -> ModelT | None:
        row = await self._inner.get(record_id)
        if row is None or not await self._is_hidden(row):
            return row
        return None

    async def list(self, **filters: Any) -> list[ModelT]:
        rows = await self._inner.list(**filters)
        if not rows or _showing.get() is True:
            return rows
        by_user = {
            user_id: await self._index.hidden(user_id)
            for user_id in {getattr(row, "user_id", None) for row in rows}
        }
        if None in by_user:
            # Analyses carry no user. Whoever reads them has read that user's
            # conversations too, and that is what fills the index.
            by_user[None] = await self._index.hidden_ids()
        if not any(by_user.values()):
            return rows
        return [
            row
            for row in rows
            if not self._touches(row, by_user[getattr(row, "user_id", None)])
        ]

    async def exists(self, record_id: str) -> bool:
        return await self.get(record_id) is not None

    async def count(self, **filters: Any) -> int:
        user_id = filters.get("user_id")
        if _showing.get() is True or (user_id and not await self._index.hidden(user_id)):
            return await self._inner.count(**filters)
        return len(await self.list(**filters))

    async def put(self, record: ModelT) -> ModelT:
        if self._name == "sessions":
            # Analysis holds a copy for a minute and writes it back. If the
            # user made the conversation private meanwhile, that must stand.
            marked = await self._index.marked(record.user_id)  # type: ignore[attr-defined]
            record.private = record.id in marked  # type: ignore[attr-defined]
        return await self._inner.put(record)

    async def add_if_absent(self, record: ModelT) -> tuple[ModelT, bool]:
        return await self._inner.add_if_absent(record)

    async def delete(self, record_id: str) -> bool:
        return await self._inner.delete(record_id)
