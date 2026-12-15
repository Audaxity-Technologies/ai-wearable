"""Following a chain of superseded facts to the one that is live.

Derived from Omi's `backend/utils/memory/canonical_lineage.py` (MIT). See
docs/OMI_ADOPTION_PLAN.md §A6.

A corrected or superseded memory is never deleted here: it keeps its row and
gains a `superseded_by` pointing at what replaced it. That makes "what did we
believe in March" answerable, and it makes a chain:

    "pitch ready Friday"  ->  "moved to Tuesday"  ->  "moved to the 9th"

`services/memory.py` has always written those links and never followed them.
It answers "which row is current" by matching on `key`, which works only while
the key never changes - and a user correction can change the title the key is
built from, after which the chain is the only thing connecting the versions.
This module follows it.

## Why a cycle check, when the writers cannot make one

They cannot, today: `superseded_by` is single-valued, `_retire` only ever
points an older row at a newer one, and `resolve_conflict` clears the keeper's
link, so every cycle I could construct broke itself. The check is not a fix
for a bug we have.

It is here because the alternative to a bounded walk is an unbounded one. This
code runs over stored rows, and stored rows outlive the invariants of whatever
wrote them - a restore from a partial backup, a repository bug, a future
writer that appends rather than overwrites. A walk with no cycle check does
not return a slightly wrong answer in that case; it hangs the request. The
cost of being certain is the twelve lines below.

When a cycle is found, the representative is `min(cycle)` rather than where
the walk happened to stop. Their comment explains why, and it is the whole
subtlety: a cycle A -> B -> C -> B resolves to B from A, but to C from C, if
you take the tail. One logical memory would then have two different answers
to "which row are you", depending on which row you asked. Taking the smallest
id in the cycle gives every entry point the same answer.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping

#: A chain longer than this is corrupt, not deep. Our longest plausible
#: lineage is a fact corrected a handful of times; a hundred is far past any
#: real history and still cheap to walk.
MAX_DEPTH = 100


def resolve_root(
    start_id: str,
    successor_of: Callable[[str], str | None],
) -> str:
    """The live row at the end of `start_id`'s chain.

    `successor_of` returns the id a row was superseded by, or `None` when the
    row is live or unknown. An id with no row at all resolves to itself: a
    dangling pointer means the successor is gone, and the last row we can
    actually see is a better answer than an error.
    """
    path: list[str] = [start_id]
    seen: dict[str, int] = {start_id: 0}

    current = start_id
    while len(path) <= MAX_DEPTH:
        nxt = successor_of(current)
        if nxt is None or nxt == current:
            return current

        if nxt in seen:
            # Closed a loop. Every row in it is equally "the" row, so pick
            # the one every entry point agrees on.
            return min(path[seen[nxt] :])

        seen[nxt] = len(path)
        path.append(nxt)
        current = nxt

    # Past MAX_DEPTH without closing a loop: a chain this long is damage, and
    # the same stable-representative rule applies.
    return min(path)


def resolve_root_in(start_id: str, successors: Mapping[str, str | None]) -> str:
    """`resolve_root` over a plain mapping of id -> superseded_by."""
    return resolve_root(start_id, lambda key: successors.get(key))


def collapse(
    ids: Iterable[str], successors: Mapping[str, str | None]
) -> list[str]:
    """One id per logical memory, in first-seen order.

    This is what makes a search result list read correctly: three versions of
    the same fact collapse to the live one, rather than filling three of the
    user's ten slots with the same thing said at different times.

    Order is the caller's, preserved, because the caller ranked them.
    """
    out: list[str] = []
    taken: set[str] = set()
    for item in ids:
        root = resolve_root_in(item, successors)
        if root in taken:
            continue
        taken.add(root)
        out.append(root)
    return out
