"""What the owner threw away, fed back to extraction.

Adopted from Omi (`backend/utils/memory/rejected_memory_feedback.py`, MIT) —
the caps are theirs, measured in production; the reasoning and the code are
ours. See docs/OMI_ADOPTION_PLAN.md §A7.

## The only free supervision in the system

Everything else this codebase does to keep extraction honest is a guard: the
quote must verify, the owner must be named or `unknown`, the date is resolved
in code. Guards catch what is unverifiable. They cannot catch what is
verifiable and still wrong — a real sentence, correctly quoted, that should
never have become a fact. Only the person who was there can catch that, and
when they do, they press delete.

That press is a labelled example. It cost nothing, it is specific to this
user's life, and until now we deleted it.

## Why so few, and for so short a time

Four limits, and each prevents a different failure:

- **Eight examples.** Negative examples are instructions; enough of them and
  they start competing with the rules in `prompts.py`, which were written
  deliberately. Eight is the newest handful, not a corpus.
- **Thirty days.** A mistake the system has stopped making should stop being
  mentioned. Without an age limit the prompt accumulates a permanent list of
  corrections for behaviour that no longer exists.
- **180 characters each, 1,600 in total.** A bound on cost that does not
  depend on how verbose the rejected memories happened to be.
- **The user message, never the system prompt.** The system prompt is
  identical for every call and therefore cacheable; splicing per-user text
  into it would make every user's prefix unique and pay for the whole prompt
  on every conversation. The examples go after the transcript, where they
  cost only themselves.

## Why it is cached, and why the cache is cleared so eagerly

Extraction runs once per conversation, so the read is not hot — but a user who
rejects four memories in a row would otherwise see their next conversation
analysed against a list that was already stale when the request began. Five
minutes is long enough to cover a burst of ingests, and any memory mutation
clears the entry, so a rejection made now is visible to the next analysis
rather than to the one after it.
"""

from __future__ import annotations

import datetime as dt

from app.core.logging import get_logger, log_event
from app.core.time_utils import utc_now
from app.models.memory import Memory, Rejection
from app.repositories.base import Repository

logger = get_logger(__name__)

#: The newest few only. More would compete with the written rules.
MAX_EXAMPLES = 8

#: Older than this and the correction is about behaviour we may have already
#: fixed; repeating it spends tokens arguing with a past self.
MAX_AGE_DAYS = 30

#: Per example, and in total. Bounds cost independently of how long the
#: rejected memories were.
MAX_EXAMPLE_CHARS = 180
MAX_TOTAL_CHARS = 1600

#: Long enough to cover a burst of ingests, short enough that a stale entry
#: is never the reason a rejection was ignored.
CACHE_TTL_SECONDS = 300


class RejectionService:
    """Records rejections, and serves the bounded set extraction may see."""

    def __init__(self, *, rejections: Repository[Rejection]) -> None:
        self._rejections = rejections
        # Cached as (id, text) pairs rather than text alone, so the API can
        # tell the user *which* of their rejections is currently teaching the
        # extractor without rendering the selection a second time.
        self._cache: dict[str, tuple[dt.datetime, list[tuple[str, str]]]] = {}

    async def record(self, memory: Memory) -> Rejection:
        """Keep the wording a rejected memory had, and nothing more."""
        rejection = Rejection(
            user_id=memory.user_id,
            content=memory.content,
            name=memory.name,
            kind=memory.kind,
            source_session_ids=list(memory.source_session_ids),
            memory_id=memory.id,
        )
        await self._rejections.put(rejection)
        self.invalidate(memory.user_id)
        log_event(
            logger,
            "memory.rejected",
            memory_id=memory.id,
            user_id=memory.user_id,
            kind=memory.kind.value,
        )
        return rejection

    def invalidate(self, user_id: str) -> None:
        """Called on any memory mutation, so a correction lands immediately."""
        self._cache.pop(user_id, None)

    async def examples(self, user_id: str) -> list[str]:
        """The bounded negative examples for this user's next extraction."""
        return [text for _, text in await self._selected(user_id)]

    async def active_ids(self, user_id: str) -> set[str]:
        """Which rejections are currently reaching the model."""
        return {row_id for row_id, _ in await self._selected(user_id)}

    async def _selected(self, user_id: str) -> list[tuple[str, str]]:
        """The chosen rejections as (id, rendered text), newest first.

        If the caps bite, the most recent corrections are the ones that
        survive — a correction made today matters more than one from the
        edge of the window.
        """
        cached = self._cache.get(user_id)
        now = utc_now()
        if cached is not None:
            stored_at, selected = cached
            if (now - stored_at).total_seconds() < CACHE_TTL_SECONDS:
                return list(selected)
            del self._cache[user_id]

        cutoff = now - dt.timedelta(days=MAX_AGE_DAYS)
        rows = [
            row
            for row in await self._rejections.list(user_id=user_id)
            if row.created_at >= cutoff
        ]
        rows.sort(key=lambda row: row.created_at, reverse=True)

        selected: list[tuple[str, str]] = []
        budget = MAX_TOTAL_CHARS
        for row in rows[:MAX_EXAMPLES]:
            text = self.render(row)
            if not text:
                continue
            if len(text) > budget:
                # Stop rather than truncate mid-sentence: half a rejected fact
                # is a statement nobody made, and we are not about to hand the
                # model one of those.
                break
            selected.append((row.id, text))
            budget -= len(text)

        self._cache[user_id] = (now, list(selected))
        return selected

    async def list_for(self, user_id: str) -> list[Rejection]:
        """Everything on record, newest first — for the user, not the model."""
        rows = await self._rejections.list(user_id=user_id)
        rows.sort(key=lambda row: row.created_at, reverse=True)
        return rows

    @staticmethod
    def render(rejection: Rejection) -> str:
        """One example line, within the per-example budget.

        The name is included only when it adds something the content does not
        already say, which is the case this exists for: "Manav" recorded as a
        person when Manav is a project.
        """
        content = " ".join(rejection.content.split())
        if not content:
            return ""
        name = " ".join(rejection.name.split())
        if name and name.lower() not in content.lower():
            line = f"{name}: {content}"
        else:
            line = content
        return line[:MAX_EXAMPLE_CHARS].rstrip()
