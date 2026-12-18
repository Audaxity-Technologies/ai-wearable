"""Noticing things, and the discipline of saying almost none of them.

Read `models/noticing` first: the cap is the design, not a page size.

## Where these come from

Nothing here does new extraction. The open-loop ledger already knows who
owes what and how long it has been quiet; the people index already knows
when somebody was last heard from; the day layer already knows what was
recorded. This file is judgement on top of those - which of the facts we
already hold is worth putting in front of someone.

That is deliberate. A noticing engine that re-derives its own truth would
be a second place for the product to be wrong about your life.

## The scoring, and why it is written out rather than tuned

Every candidate scores on the same scale so they can be ranked against each
other: an overdue promise of yours competes directly with a three-week
silence from a colleague, and the better one wins. The weights below are
stated as constants with reasons, because a magic number in a ranking
function is a product decision nobody can review.

## What it refuses to do

**It never says you forgot.** It says what the records show - "nothing has
mentioned this since the 20th" - which the user can check. The other
version they can only resent.

**It never notices something with no evidence.** Every noticing carries the
words that justify it, and one that cannot is dropped rather than shown
with a confident summary and nothing underneath.

**It never acts.** `suggestion` is a sentence, not a button that fires.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Sequence

from app.models.noticing import (
    MAX_NOTICINGS,
    Noticing,
    NoticingKind,
    NoticingList,
    PrepBrief,
)
from app.models.people import PersonSummary
from app.services.loops import LoopSide, OpenLoop, OpenLoopLedger

# --- how long before silence means something ------------------------------

#: A commitment of your own with no date, unmentioned this long, is worth
#: raising. Shorter than the ledger's own "gone quiet" mark because a
#: noticing is a prompt, not a verdict.
STALE_AFTER_DAYS = 5

#: Something somebody else took on. Longer, because chasing people too
#: early is how an assistant becomes embarrassing.
ASK_STALE_AFTER_DAYS = 7

#: A dated commitment this close is worth mentioning.
DUE_SOON_DAYS = 2

#: Mentioned in this many separate conversations and still not done.
DRIFT_SESSIONS = 3

#: Somebody must have been in this many conversations before their silence
#: means anything. Two is a coincidence, not a relationship.
RELATIONSHIP_SESSIONS = 3

#: ...and the silence must be this long AND this far out of character.
QUIET_MIN_DAYS = 10
QUIET_GAP_MULTIPLE = 3.0

# --- weights --------------------------------------------------------------

#: An overdue promise is the single most actionable thing this product can
#: surface, so it outranks everything by construction.
W_OVERDUE = 100.0
#: Something arriving within days: useful, but the user can see it coming.
W_DUE_SOON = 60.0
#: Yours, open and quiet.
W_STALE = 40.0
#: Theirs, open and quiet. Slightly under your own: an assistant should be
#: readier to remind you of your word than of someone else's.
W_UNANSWERED = 35.0
#: Repeatedly raised and never done. The pattern is the signal.
W_DRIFT = 45.0
#: A relationship going quiet. Real, but never urgent.
W_QUIET_PERSON = 25.0
#: Per day of silence, so an older thing edges out a newer one of the same
#: kind. Capped so that age alone cannot overtake a stronger kind.
W_PER_DAY = 0.8
MAX_AGE_BONUS = 20.0


def _age_bonus(days: int) -> float:
    return min(MAX_AGE_BONUS, max(0, days) * W_PER_DAY)


def _days_quiet(loop: OpenLoop, now: dt.datetime) -> int:
    return max(0, (now.date() - loop.last_mentioned_at.date()).days)


def _said_on(loop: OpenLoop) -> str:
    """"14 Nov". Built by hand because "%-d" is a GNU extension that
    raises on Windows, which is where this is developed."""
    when = loop.last_mentioned_at
    return f"{when.day} {when.strftime('%b')}"


def _when_said(loop: OpenLoop, now: dt.datetime) -> str:
    """Where it was said, in the shortest form that is still true.

    "Meeting with colleague is today / From 26 Nov." reads as "from
    today", which is noise occupying a line that could carry meaning.
    """
    days = (now.date() - loop.last_mentioned_at.date()).days
    if days <= 0:
        return "Said earlier today."
    if days == 1:
        return "Said yesterday."
    return f"Said on {_said_on(loop)}."


def _from_loop(
    loop: OpenLoop,
    kind: NoticingKind,
    *,
    title: str,
    detail: str,
    score: float,
    suggestion: str,
    now: dt.datetime,
) -> Noticing:
    return Noticing(
        kind=kind,
        title=title,
        detail=detail,
        score=round(score, 2),
        task_id=loop.task_id,
        person_name=loop.counterparty,
        quotes=[loop.quote] if loop.quote else [],
        due_date=loop.due_date,
        days_quiet=_days_quiet(loop, now),
        suggestion=suggestion,
    )


def _commitment_noticings(
    ledger: OpenLoopLedger, now: dt.datetime
) -> list[Noticing]:
    out: list[Noticing] = []
    today = now.date()

    for loop in (*ledger.owed_by_me, *ledger.shared):
        quiet = _days_quiet(loop, now)
        mine = loop.side is LoopSide.MINE
        subject = "You" if mine else "You and the others"

        if loop.is_overdue and loop.due_date:
            late = (today - loop.due_date).days
            out.append(
                _from_loop(
                    loop,
                    NoticingKind.DUE_SOON if late <= 0 else NoticingKind.STALE_COMMITMENT,
                    title=f"“{loop.title}” was due {late} day"
                    f"{'' if late == 1 else 's'} ago",
                    detail=f"{subject} said so on {_said_on(loop)}, and it is"
                    " still open.",
                    score=W_OVERDUE + _age_bonus(late),
                    suggestion="Close it, move the date, or drop it.",
                    now=now,
                )
            )
            continue

        if loop.due_date and 0 <= (loop.due_date - today).days <= DUE_SOON_DAYS:
            days = (loop.due_date - today).days
            when = "today" if days == 0 else "tomorrow" if days == 1 else f"in {days} days"
            out.append(
                _from_loop(
                    loop,
                    NoticingKind.DUE_SOON,
                    title=f"“{loop.title}” is due {when}",
                    detail=_when_said(loop, now),
                    score=W_DUE_SOON + (DUE_SOON_DAYS - days),
                    suggestion="",
                    now=now,
                )
            )
            continue

        if loop.mention_sessions >= DRIFT_SESSIONS:
            out.append(
                _from_loop(
                    loop,
                    NoticingKind.DRIFTING,
                    title=f"“{loop.title}” has come up {loop.mention_sessions}"
                    " times and is still open",
                    detail="Raised again and again without being closed.",
                    score=W_DRIFT + loop.mention_sessions,
                    suggestion="Worth deciding whether it is actually going"
                    " to happen.",
                    now=now,
                )
            )
            continue

        if quiet >= STALE_AFTER_DAYS and not loop.due_date:
            out.append(
                _from_loop(
                    loop,
                    NoticingKind.STALE_COMMITMENT,
                    title=f"“{loop.title}” has not come up since"
                    f" {_said_on(loop)}",
                    detail=f"{subject} took it on {loop.days_open} days ago"
                    " and nothing has mentioned it since.",
                    score=W_STALE + _age_bonus(quiet),
                    suggestion="",
                    now=now,
                )
            )

    # Unattributed loops, for DATES ONLY.
    #
    # The ledger keeps these apart because nobody clearly owns them, and
    # that separation must survive into the wording here: "you have not
    # mentioned this" is a claim about a person we do not have. A DATE is
    # not - "the clients meeting is today" is a fact about the world
    # whoever is doing it, and withholding it because the owner is unclear
    # would hide the most useful half of the list. Historically 83% of
    # commitments landed here, so skipping them skipped almost everything.
    for loop in ledger.unattributed:
        if not loop.due_date:
            continue
        if loop.is_overdue:
            late = (today - loop.due_date).days
            out.append(
                _from_loop(
                    loop,
                    NoticingKind.STALE_COMMITMENT,
                    title=f"“{loop.title}” was due {late} day"
                    f"{'' if late == 1 else 's'} ago",
                    detail="Nobody was clearly named for this one.",
                    score=W_OVERDUE - 10 + _age_bonus(late),
                    suggestion="Close it, or say whose it is.",
                    now=now,
                )
            )
        elif 0 <= (loop.due_date - today).days <= DUE_SOON_DAYS:
            days = (loop.due_date - today).days
            when = (
                "today" if days == 0 else "tomorrow" if days == 1 else f"in {days} days"
            )
            out.append(
                _from_loop(
                    loop,
                    NoticingKind.DUE_SOON,
                    title=f"“{loop.title}” is {when}",
                    detail=_when_said(loop, now),
                    score=W_DUE_SOON - 5 + (DUE_SOON_DAYS - days),
                    suggestion="",
                    now=now,
                )
            )

    for loop in ledger.owed_to_me:
        quiet = _days_quiet(loop, now)
        who = loop.counterparty or "Someone"
        if loop.is_overdue and loop.due_date:
            late = (today - loop.due_date).days
            out.append(
                _from_loop(
                    loop,
                    NoticingKind.UNANSWERED_ASK,
                    title=f"{who} was going to “{loop.title}” by"
                    f" {loop.due_date.isoformat()}",
                    detail=f"That was {late} day{'' if late == 1 else 's'} ago.",
                    score=W_OVERDUE - 5 + _age_bonus(late),
                    suggestion=f"Ask {who} where it stands.",
                    now=now,
                )
            )
        elif quiet >= ASK_STALE_AFTER_DAYS:
            out.append(
                _from_loop(
                    loop,
                    NoticingKind.UNANSWERED_ASK,
                    title=f"{who} took on “{loop.title}” and it has gone quiet",
                    detail=f"Last mentioned {_said_on(loop)}, {quiet} days ago.",
                    score=W_UNANSWERED + _age_bonus(quiet),
                    suggestion=f"Ask {who} where it stands.",
                    now=now,
                )
            )

    return out


def _quiet_people(
    people: Iterable[PersonSummary], now: dt.datetime
) -> list[Noticing]:
    """Relationships that have gone quieter than they usually are.

    Measured against each person's OWN rhythm rather than a fixed
    threshold. Someone you speak to daily is notable after a week; someone
    you speak to monthly is not, and a fixed cutoff would nag about the
    second while missing the first.
    """
    out: list[Noticing] = []
    for person in people:
        if person.is_self or person.session_count < RELATIONSHIP_SESSIONS:
            continue
        if person.first_seen is None or person.last_seen is None:
            continue

        silent = (now - person.last_seen).days
        if silent < QUIET_MIN_DAYS:
            continue

        span = max(1, (person.last_seen - person.first_seen).days)
        usual_gap = span / max(1, person.session_count - 1)
        if silent < usual_gap * QUIET_GAP_MULTIPLE:
            continue

        out.append(
            Noticing(
                kind=NoticingKind.GOING_QUIET,
                title=f"{person.canonical_name} has not come up in"
                f" {silent} days",
                detail=f"Before that, every {round(usual_gap)} days or so"
                f" across {person.session_count} conversations.",
                score=W_QUIET_PERSON + _age_bonus(silent),
                person_id=person.id,
                person_name=person.canonical_name,
                days_quiet=silent,
                # No quote: this is a statement about absence, and there
                # is nothing to quote for something that was not said.
                suggestion="",
            )
        )
    return out


def build_noticings(
    ledger: OpenLoopLedger,
    people: Sequence[PersonSummary],
    *,
    now: dt.datetime,
    limit: int = MAX_NOTICINGS,
) -> NoticingList:
    """Rank every candidate against every other, then keep a few.

    Pure, like `build_ledger`: no repository and no clock, so the ranking
    is testable and "quiet" is judged in the caller's timezone.
    """
    candidates = [
        *_commitment_noticings(ledger, now),
        *_quiet_people(people, now),
    ]
    candidates.sort(key=lambda item: (-item.score, item.title))

    # At most one per task or person. Several rules can fire on the same
    # commitment, and showing a thing twice in a list of five wastes a
    # fifth of the only attention this screen gets.
    seen: set[str] = set()
    kept: list[Noticing] = []
    for item in candidates:
        key = item.task_id or item.person_id or item.title
        if key in seen:
            continue
        seen.add(key)
        kept.append(item)

    return NoticingList(
        noticings=kept[:limit],
        considered=len(kept),
        generated_at=now,
    )


def build_prep_brief(
    person: PersonSummary,
    ledger: OpenLoopLedger,
    *,
    now: dt.datetime,
    related_task_ids: frozenset[str] = frozenset(),
    recent: Sequence[str] = (),
) -> PrepBrief:
    """Everything open with one person.

    Pulled, never pushed. The user asks for it at the moment before they
    see somebody, which is the one moment it cannot be noise - and is why
    it has no cap and no scoring.

    `related_task_ids` is what makes "what you owe THEM" answerable. A task
    records who will do it, never who it was promised to, so your own
    commitments cannot be filtered by counterparty. What they can be
    filtered by is the conversation they came out of: a promise made in a
    conversation this person was in is a promise to them. The caller
    computes that set, because it needs the repositories and this function
    stays pure.
    """
    name = person.canonical_name

    def about_them(loop: OpenLoop) -> bool:
        return bool(
            loop.counterparty and loop.counterparty.casefold() == name.casefold()
        )

    return PrepBrief(
        person_id=person.id,
        name=name,
        last_seen=person.last_seen,
        conversations=person.session_count,
        they_owe=[
            _from_loop(
                loop,
                NoticingKind.UNANSWERED_ASK,
                title=loop.title,
                detail=f"Since {_said_on(loop)}"
                + (f", due {loop.due_date.day} {loop.due_date:%b}" if loop.due_date else ""),
                score=0.0,
                suggestion="",
                now=now,
            )
            for loop in ledger.owed_to_me
            if about_them(loop)
        ],
        you_owe=[
            _from_loop(
                loop,
                NoticingKind.STALE_COMMITMENT,
                title=loop.title,
                detail=f"Since {_said_on(loop)}"
                + (f", due {loop.due_date.day} {loop.due_date:%b}" if loop.due_date else ""),
                score=0.0,
                suggestion="",
                now=now,
            )
            for loop in ledger.owed_by_me
            if loop.task_id in related_task_ids
        ],
        together=[
            _from_loop(
                loop,
                NoticingKind.DRIFTING,
                title=loop.title,
                detail=f"Since {_said_on(loop)}",
                score=0.0,
                suggestion="",
                now=now,
            )
            for loop in ledger.shared
            if loop.task_id in related_task_ids
        ],
        recent=list(recent),
    )
