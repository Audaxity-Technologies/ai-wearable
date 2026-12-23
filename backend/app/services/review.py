"""Which loops to ask about today, and how to word the question.

Pure, like `services/loops.py`: no repository and no clock. `now` and `today`
are passed in, so "overdue", "gone quiet" and "asked too recently" are judged
in the user's timezone rather than in UTC, and a seventy-day replay is a test
rather than a wait.

Adopted from Omi's `backend/utils/open_loops/` (MIT), whose thresholds are
reproduced in docs/OMI_ADOPTION_PLAN.md §C. Three of their rules are the
substance here, and each exists because the obvious implementation is wrong:

- **A loop stops being asked about long before it stops being recorded.** A
  commitment nobody has mentioned in three weeks is not evidence of anything;
  continuing to ask about it trains the user to dismiss the surface. The
  ledger still shows it. We just stop interrupting.
- **Terminal means terminal.** "Stop asking" that quietly reverses the next
  time the same work is mentioned is worse than never offering the button.
- **A day has a budget.** Three cards, chosen by score, and the rest held for
  tomorrow - because a surface that shows everything is one the user learns
  to scroll past.

## What the cards may say

Their rule, kept: a card "must be self-contained: names who and what in
recognizable words, says which conversation and weekday it came from, and why
now". And no inference - nothing about relationships, health or legal
exposure. We get that for free: every string below is assembled from stored
fields by a template, so there is no model in this path to infer anything.
The deliberate consequence is that the wording is plainer than a model's
would be. That is the trade, and it is the right way round.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Mapping, Sequence
from zoneinfo import ZoneInfo

from app.core.errors import NotFoundError
from app.core.logging import get_logger, log_event
from app.core.time_utils import utc_now
from app.models.review import (
    LoopReview,
    ReviewAnswer,
    ReviewCard,
    ReviewQueue,
    ReviewState,
)
from app.models.tasks import TaskStatus
from app.services.loops import LoopSide, OpenLoop

logger = get_logger(__name__)

#: How long after asking before the same loop may be asked again. Two days,
#: from their store: long enough not to nag, short enough that a loop the
#: user keeps skipping still comes back while it matters.
RE_ASK_COOLDOWN_DAYS = 2

#: "Remind me" pushes the card out by this much. The same two days - the
#: answer means "not now", not "not this week".
SNOOZE_DAYS = 2

#: How long a loop keeps earning a card with no further signal, by side.
#:
#: Their windows, mapped onto our buckets. Something the user took on
#: themselves gets longer than a bare mention, because they are the one who
#: can act on it; something another person owes gets longest, because
#: chasing it is the thing a person genuinely cannot do from memory, and
#: because the silence is the signal.
DORMANT_AFTER_DAYS = {
    LoopSide.MINE: 10,
    LoopSide.THEIRS: 14,
    LoopSide.SHARED: 7,
    LoopSide.UNATTRIBUTED: 7,
}
DEFAULT_DORMANT_AFTER_DAYS = 7

#: After dropping a loop, how long before a genuine re-mention may reopen it.
#: Their 14 days. The cooldown is what makes "stop asking" mean it: without
#: it, the next conversation that touches the same work undoes the answer.
REMENTION_COOLDOWN_DAYS = 14

#: How near a deadline must be, *either side*, to count as imminent and to
#: re-arm a loop sitting inside its re-ask cooldown.
#:
#: Either side is the part worth saying. "Overdue" alone cannot re-arm the
#: cooldown, or a loop six weeks past its date would earn a card every single
#: day - the precise nagging the daily budget exists to prevent. What re-arms
#: it is the deadline being *now*: the days around it, when saying something
#: twice is the point. After that the loop is ordinary again, keeps its
#: overdue score, and goes dormant on schedule.
DUE_SOON_DAYS = 2

#: Cards per day, and the score one must reach to take a slot.
MAX_SLOTS = 3
MIN_VALUE = 3

#: A card's question and context together. Their ~180; a notification that
#: is cut off mid-sentence is worse than a shorter one.
MAX_CARD_CHARS = 180

#: Refusal reasons, so a day with no cards is explicable. Counted on the
#: queue, never logged with the loop's text.
REFUSED_TERMINAL = "terminal"
REFUSED_SNOOZED = "snoozed"
REFUSED_COOLDOWN = "asked_recently"
REFUSED_DORMANT = "dormant"
REFUSED_LOW_VALUE = "below_threshold"


def dormant_after(side: LoopSide) -> int:
    return DORMANT_AFTER_DAYS.get(side, DEFAULT_DORMANT_AFTER_DAYS)


def is_due_soon(loop: OpenLoop, today: dt.date) -> bool:
    """Whether the deadline is right about now, before it or just after.

    An undated loop is never "due soon" however old it is - that is what
    `gone_quiet` is for. Conflating the two would make every stale mention
    urgent.
    """
    if loop.due_date is None:
        return False
    return abs((loop.due_date - today).days) <= DUE_SOON_DAYS


def value_of(loop: OpenLoop, *, today: dt.date) -> tuple[int, list[str]]:
    """How much this loop has earned a slot, and why.

    Returned with its reasons rather than as a bare number: a ranking nobody
    can explain is one nobody can correct, and the reasons go on the card so
    the user sees the same justification we did.

        overdue              +3   a date has passed
        due soon             +2   within DUE_SOON_DAYS
        gone quiet           +2   old and never raised again
        raised again         +1   more than one conversation supported it
        someone to chase     +1   a named counterparty
        nobody owns it       -1   there is no one to ask

    The threshold is `MIN_VALUE`, so a dated overdue loop qualifies alone, a
    quiet loop needs one more signal, and a fresh unattributed mention does
    not qualify at all - which is correct. "Somebody said something once" is
    not a reason to interrupt anyone.
    """
    score = 0
    reasons: list[str] = []

    if loop.is_overdue:
        score += 3
        reasons.append("overdue")
    elif is_due_soon(loop, today):
        score += 2
        reasons.append("due_soon")

    if loop.gone_quiet:
        score += 2
        reasons.append("gone_quiet")
    if loop.raised_again:
        score += 1
        reasons.append("raised_again")
    if loop.counterparty:
        score += 1
        reasons.append("has_counterparty")
    if loop.side is LoopSide.UNATTRIBUTED:
        score -= 1
        reasons.append("unattributed")

    return score, reasons


def refusal(
    loop: OpenLoop,
    review: LoopReview | None,
    *,
    now: dt.datetime,
    today: dt.date,
) -> str | None:
    """Why this loop may not be asked about, or `None` if it may.

    Order matters and is the order a person would use: an answer already
    given outranks everything, then an answer that said "later", then how
    recently we asked, then whether the loop is still live at all.
    """
    if review is not None:
        if review.state.is_terminal and not _remention_reopens(review, loop, now=now):
            return REFUSED_TERMINAL

        if (
            review.snoozed_until is not None
            and review.snoozed_until > now
            # A date that has arrived outranks a snooze. "Remind me later"
            # was not a request to be told after the deadline.
            and not loop.is_overdue
        ):
            return REFUSED_SNOOZED

        if review.last_asked_at is not None:
            since = (now - review.last_asked_at).days
            if since < RE_ASK_COOLDOWN_DAYS and not is_due_soon(loop, today):
                # Re-armed by an imminent date, and only by that. Their rule:
                # the cooldown protects the user from repetition, not from
                # the one case where repetition is the point.
                return REFUSED_COOLDOWN

    if loop.days_open > dormant_after(loop.side) and not loop.raised_again:
        # Still in the ledger, still searchable, no longer interrupting. A
        # second conversation about it lifts this immediately.
        return REFUSED_DORMANT

    return None


def _remention_reopens(
    review: LoopReview, loop: OpenLoop, *, now: dt.datetime
) -> bool:
    """Whether a dropped loop has earned a second hearing.

    Both conditions, never one: a genuinely new conversation about the work
    *and* enough time since the user said to stop. A re-mention alone would
    let the same week's chatter undo the answer; time alone would reopen a
    loop nobody has spoken about since.
    """
    if review.dropped_at is None:
        return False
    if (now - review.dropped_at).days < REMENTION_COOLDOWN_DAYS:
        return False
    return loop.mention_sessions > review.dropped_at_mentions


def _weekday(when: dt.datetime) -> str:
    """"Tue 4 Nov" - the weekday a person actually remembers a day by.

    Built by hand rather than with `%-d`, which is glibc-only and raises on
    Windows, and `%#d`, which is the reverse. The day number is an integer;
    formatting it does not need a platform.
    """
    return f"{when:%a} {when.day} {when:%b}"


def build_card(
    loop: OpenLoop,
    review: LoopReview | None,
    *,
    today: dt.date,
) -> ReviewCard:
    """One self-contained question.

    Named subjects, the weekday it came from, and why it is being asked -
    assembled, never generated. The length cap is enforced by shortening the
    context, never the question: a card that loses its "why now" is still a
    card, while one that loses its subject is noise.
    """
    value, reasons = value_of(loop, today=today)
    who = loop.counterparty or ""
    when = _weekday(loop.opened_at)

    match loop.side:
        case LoopSide.THEIRS:
            question = f"Did {who} {_lower_first(loop.title)}?"
            context = f"{who} took it on {when}"
        case LoopSide.MINE:
            question = f"Did you {_lower_first(loop.title)}?"
            context = f"You said so {when}"
        case LoopSide.SHARED:
            question = f"Has anyone {_lower_first(loop.title)}?"
            context = f"Agreed together {when}"
        case _:
            question = f"Is this done — {loop.title}?"
            context = f"Came up {when}, nobody took it on"

    if loop.project:
        context = f"{context} · {loop.project}"

    why = _why_now(loop, today)
    if why:
        context = f"{context} — {why}"

    # Shorten the context, never the question.
    budget = MAX_CARD_CHARS - len(question) - 1
    if budget > 0 and len(context) > budget:
        context = context[: max(0, budget - 1)].rstrip(" ·—-") + "…"
    elif budget <= 0:
        context = ""

    return ReviewCard(
        task_id=loop.task_id,
        question=question,
        context=context,
        side=loop.side,
        counterparty=loop.counterparty,
        project=loop.project,
        due_date=loop.due_date,
        value=value,
        reasons=reasons,
        asked_count=review.asked_count if review is not None else 0,
    )


def _why_now(loop: OpenLoop, today: dt.date) -> str:
    """The one phrase that says why this is in front of the user today.

    Only ever a restatement of a stored field. "Overdue" means a date passed,
    "no follow-up since" means our records hold no later mention - which is
    said that way on purpose, because it is a claim about the records and not
    about whether anyone has forgotten.
    """
    if loop.is_overdue and loop.due_date is not None:
        days = (today - loop.due_date).days
        return "due yesterday" if days == 1 else f"{days} days overdue"
    if is_due_soon(loop, today) and loop.due_date is not None:
        days = (loop.due_date - today).days
        if days <= 0:
            return "due today"
        return "due tomorrow" if days == 1 else f"due in {days} days"
    if loop.gone_quiet:
        return "no follow-up since"
    if loop.raised_again:
        return f"raised in {loop.mention_sessions} conversations"
    return ""


def _lower_first(title: str) -> str:
    """"Send the forms" -> "send the forms", leaving "Pulkit" alone.

    Only the first character, and only when the word is not already
    capitalised elsewhere - lowercasing a proper noun reads as a typo.
    """
    if not title:
        return title
    head, _, _rest = title.partition(" ")
    if head[1:].lower() != head[1:]:
        return title
    return title[0].lower() + title[1:]


_SIDE_RANK = {
    LoopSide.THEIRS: 0,
    LoopSide.MINE: 1,
    LoopSide.SHARED: 2,
    LoopSide.UNATTRIBUTED: 3,
}


def _slot_key(card: ReviewCard, today: dt.date) -> tuple[int, int, int, str]:
    """Which cards take the day's slots.

    Dated-and-imminent first, then by score, then what somebody else owes -
    chasing another person is the thing a user cannot do from memory, while
    their own commitments are already in front of them. `task_id` last so the
    order is stable across two calls on the same data.
    """
    imminent = "overdue" in card.reasons or "due_soon" in card.reasons
    return (
        0 if imminent else 1,
        -card.value,
        _SIDE_RANK.get(card.side, 9),
        card.task_id,
    )


def select_cards(
    loops: Iterable[OpenLoop],
    reviews: Mapping[str, LoopReview] | None = None,
    *,
    now: dt.datetime,
    today: dt.date,
    slots: int = MAX_SLOTS,
) -> ReviewQueue:
    """Today's queue: at most `slots` cards, with the refusals counted."""
    reviews = dict(reviews or {})
    queue = ReviewQueue()
    eligible: list[ReviewCard] = []

    for loop in loops:
        review = reviews.get(loop.task_id)
        reason = refusal(loop, review, now=now, today=today)
        if reason is not None:
            queue.refusals[reason] = queue.refusals.get(reason, 0) + 1
            continue

        card = build_card(loop, review, today=today)
        if card.value < MIN_VALUE:
            queue.refusals[REFUSED_LOW_VALUE] = (
                queue.refusals.get(REFUSED_LOW_VALUE, 0) + 1
            )
            continue
        eligible.append(card)

    eligible.sort(key=lambda card: _slot_key(card, today))
    queue.cards = eligible[:slots]
    queue.held_back = max(0, len(eligible) - slots)
    return queue


def all_loops(ledger) -> Sequence[OpenLoop]:
    """Every bucket, flattened. The queue ranks across all four."""
    return (
        *ledger.owed_to_me,
        *ledger.owed_by_me,
        *ledger.shared,
        *ledger.unattributed,
    )


# --- wiring ---------------------------------------------------------------
#
# Everything above is a pure function over data and is tested as one.
# Everything below reaches a repository. The split is the same one
# `services/loops.py` and `services/tasks.py` already keep, here in one file
# because the stateful half is thirty lines and splitting it would mean two
# files neither of which explains itself.


class ReviewService:
    """Puts the questions, and records the answers."""

    def __init__(self, *, reviews, tasks) -> None:
        self._reviews = reviews
        self._tasks = tasks

    async def _by_task(self, user_id: str) -> dict[str, LoopReview]:
        rows = await self._reviews.list(user_id=user_id)
        return {row.task_id: row for row in rows}

    async def queue(
        self,
        *,
        user_id: str,
        self_names: Sequence[str] = (),
        tz: str = "UTC",
        slots: int = MAX_SLOTS,
    ) -> ReviewQueue:
        """Today's cards. Reads only — asking is `mark_asked`.

        Separate on purpose: a client that renders the queue twice, or
        prefetches it, must not burn the user's re-ask cooldown. The cooldown
        starts when the question is *put*, which only the caller knows.
        """
        ledger = await self._tasks.open_loops(
            user_id=user_id, self_names=self_names, tz=tz
        )
        now = _now_in(tz)
        return select_cards(
            all_loops(ledger),
            await self._by_task(user_id),
            now=now,
            today=now.date(),
            slots=slots,
        )

    async def mark_asked(self, *, user_id: str, task_ids: Sequence[str]) -> int:
        """Record that these cards were shown. Starts the re-ask cooldown."""
        now = utc_now()
        for task_id in task_ids:
            review = await self._for_task(user_id, task_id)
            review.last_asked_at = now
            review.asked_count += 1
            # Showing it again clears a snooze that has expired, so the row
            # does not carry a stale date forever.
            if review.snoozed_until is not None and review.snoozed_until <= now:
                review.snoozed_until = None
                review.state = ReviewState.PENDING
            review.touch()
            await self._reviews.put(review)
        return len(task_ids)

    async def answer(
        self, *, user_id: str, task_id: str, answer: ReviewAnswer
    ) -> LoopReview:
        """What the user said, and what it does.

        `DONE` completes the task rather than recording completion here.
        There is one answer to "is this done" and it lives on the task, where
        the ledger, the briefing and search all already read it.
        """
        # Checked for every answer, not just the two that happen to read the
        # task below: "remind me" about a task that does not exist would
        # otherwise store a row keyed to nothing.
        task = await self._tasks.get(task_id, user_id=user_id)
        review = await self._for_task(user_id, task_id)
        now = utc_now()

        match answer:
            case ReviewAnswer.DONE:
                await self._tasks.update(task_id, status=TaskStatus.DONE)
                # The task leaving `PENDING` takes the loop out of the
                # ledger, so no review state is needed to suppress it.
                review.state = ReviewState.PENDING
                review.snoozed_until = None
            case ReviewAnswer.REMIND:
                review.state = ReviewState.SNOOZED
                review.snoozed_until = now + dt.timedelta(days=SNOOZE_DAYS)
            case ReviewAnswer.DROP:
                review.state = ReviewState.DROPPED
                review.dropped_at = now
                # Snapshot the loop's activity, so a later conversation about
                # the same work is distinguishable from this same stale row.
                review.dropped_at_mentions = max(1, len(task.source_session_ids))
                review.snoozed_until = None

        review.touch()
        await self._reviews.put(review)
        log_event(
            logger,
            "loop.answered",
            task_id=task_id,
            answer=answer.value,
            asked_count=review.asked_count,
        )
        return review

    async def _for_task(self, user_id: str, task_id: str) -> LoopReview:
        existing = await self._by_task(user_id)
        return existing.get(task_id) or LoopReview(
            user_id=user_id, task_id=task_id
        )

    async def purge_orphans(self) -> int:
        """Delete reviews whose task is gone.

        A sweep rather than a cascade, on purpose. Coupling this to
        `TaskService.delete_for_session` would mean a cycle - the review
        service already holds the task service - and would still miss every
        other route by which a task can disappear. Checking the task's
        existence covers all of them with one rule, and the set is small: one
        row per loop that has actually been asked about.

        An orphan is already unreachable, since the queue is built from open
        tasks. This is about not retaining it, not about correctness.
        """
        removed = 0
        for row in await self._reviews.list():
            try:
                await self._tasks.get(row.task_id)
            except NotFoundError:
                await self._reviews.delete(row.id)
                removed += 1
        return removed


def _now_in(tz: str) -> dt.datetime:
    try:
        return utc_now().astimezone(ZoneInfo(tz))
    except Exception:  # pragma: no cover - tz validated on write
        return utc_now()
