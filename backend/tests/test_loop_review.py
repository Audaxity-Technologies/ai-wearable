"""Asking "did it happen?" without becoming the thing the user mutes.

The lifecycle rules, each tested against the mistake it prevents. See
docs/OMI_ADOPTION_PLAN.md §C.
"""

from __future__ import annotations

import datetime as dt

import pytest

from app.models.analysis import DateResolution, SpeechAct
from app.models.review import LoopReview, ReviewState
from app.services.loops import LoopSide, OpenLoop
from app.services.review import (
    DORMANT_AFTER_DAYS,
    MAX_CARD_CHARS,
    MIN_VALUE,
    REFUSED_COOLDOWN,
    REFUSED_DORMANT,
    REFUSED_LOW_VALUE,
    REFUSED_SNOOZED,
    REFUSED_TERMINAL,
    REMENTION_COOLDOWN_DAYS,
    build_card,
    refusal,
    select_cards,
    value_of,
)

NOW = dt.datetime(2026, 11, 20, 9, 0, tzinfo=dt.UTC)
TODAY = NOW.date()


def loop(
    task_id: str = "task-1",
    *,
    side: LoopSide = LoopSide.THEIRS,
    title: str = "Send the compliance forms",
    counterparty: str | None = "Pulkit",
    days_open: int = 3,
    mentions: int = 1,
    due: str | None = None,
    overdue: bool = False,
    project: str | None = None,
) -> OpenLoop:
    opened = NOW - dt.timedelta(days=days_open)
    return OpenLoop(
        task_id=task_id,
        title=title,
        side=side,
        act=SpeechAct.COMMITMENT,
        counterparty=counterparty if side is LoopSide.THEIRS else None,
        project=project,
        opened_at=opened,
        last_mentioned_at=opened,
        mention_sessions=mentions,
        due_date=dt.date.fromisoformat(due) if due else None,
        due_resolution=(
            DateResolution.CONFIDENT if due else DateResolution.NONE
        ),
        is_overdue=overdue,
        days_open=days_open,
    )


def review(task_id: str = "task-1", **kwargs) -> LoopReview:
    return LoopReview(user_id="manan", task_id=task_id, **kwargs)


# --- what earns a slot -----------------------------------------------------


def test_a_fresh_mention_nobody_owns_is_not_worth_asking() -> None:
    """"Somebody said something once" is not a reason to interrupt anyone."""
    score, _ = value_of(
        loop(side=LoopSide.UNATTRIBUTED, counterparty=None), today=TODAY
    )
    assert score < MIN_VALUE


def test_an_overdue_loop_qualifies_on_its_own() -> None:
    score, reasons = value_of(loop(due="2026-11-17", overdue=True), today=TODAY)
    assert score >= MIN_VALUE
    assert "overdue" in reasons


def test_a_quiet_loop_needs_a_second_signal() -> None:
    """Old and silent is suggestive. Old, silent and twice-raised is a case."""
    quiet = loop(days_open=20, counterparty=None, side=LoopSide.SHARED)
    assert value_of(quiet, today=TODAY)[0] < MIN_VALUE

    chased = loop(days_open=20, side=LoopSide.THEIRS)
    assert value_of(chased, today=TODAY)[0] >= MIN_VALUE


def test_an_undated_loop_is_never_due_soon() -> None:
    """However old. Staleness is `gone_quiet`; urgency needs a date."""
    _score, reasons = value_of(loop(days_open=90), today=TODAY)
    assert "due_soon" not in reasons
    assert "overdue" not in reasons


def test_the_reasons_explain_the_score() -> None:
    """A ranking nobody can explain is one nobody can correct."""
    score, reasons = value_of(
        loop(days_open=20, mentions=1, due="2026-11-10", overdue=True),
        today=TODAY,
    )
    assert reasons == ["overdue", "gone_quiet", "has_counterparty"]
    assert score == 3 + 2 + 1


# --- when not to ask -------------------------------------------------------


def test_a_dropped_loop_is_not_asked_again() -> None:
    dropped = review(
        state=ReviewState.DROPPED, dropped_at=NOW - dt.timedelta(days=1)
    )
    assert (
        refusal(loop(overdue=True, due="2026-11-01"), dropped, now=NOW, today=TODAY)
        == REFUSED_TERMINAL
    )


def test_a_re_mention_alone_does_not_undo_a_drop() -> None:
    """Otherwise the same week's chatter reverses the user's answer."""
    dropped = review(
        state=ReviewState.DROPPED,
        dropped_at=NOW - dt.timedelta(days=2),
        dropped_at_mentions=1,
    )
    assert (
        refusal(loop(mentions=3), dropped, now=NOW, today=TODAY)
        == REFUSED_TERMINAL
    )


def test_time_alone_does_not_undo_a_drop_either() -> None:
    """A loop nobody has spoken about since stays dropped, however long."""
    dropped = review(
        state=ReviewState.DROPPED,
        dropped_at=NOW - dt.timedelta(days=REMENTION_COOLDOWN_DAYS + 30),
        dropped_at_mentions=2,
    )
    assert (
        refusal(loop(mentions=2, days_open=3), dropped, now=NOW, today=TODAY)
        == REFUSED_TERMINAL
    )


def test_both_together_reopen_it() -> None:
    dropped = review(
        state=ReviewState.DROPPED,
        dropped_at=NOW - dt.timedelta(days=REMENTION_COOLDOWN_DAYS + 1),
        dropped_at_mentions=1,
    )
    assert (
        refusal(
            loop(mentions=2, days_open=3, overdue=True, due="2026-11-01"),
            dropped,
            now=NOW,
            today=TODAY,
        )
        is None
    )


def test_a_snooze_holds_the_card_back() -> None:
    snoozed = review(
        state=ReviewState.SNOOZED, snoozed_until=NOW + dt.timedelta(days=1)
    )
    assert refusal(loop(), snoozed, now=NOW, today=TODAY) == REFUSED_SNOOZED


def test_an_arrived_deadline_outranks_a_snooze() -> None:
    """"Remind me later" was not a request to be told after the deadline."""
    snoozed = review(
        state=ReviewState.SNOOZED, snoozed_until=NOW + dt.timedelta(days=1)
    )
    assert (
        refusal(
            loop(due="2026-11-18", overdue=True), snoozed, now=NOW, today=TODAY
        )
        is None
    )


def test_asking_twice_in_a_day_is_refused() -> None:
    asked = review(last_asked_at=NOW - dt.timedelta(hours=6), asked_count=1)
    assert refusal(loop(), asked, now=NOW, today=TODAY) == REFUSED_COOLDOWN


def test_an_imminent_date_re_arms_the_cooldown() -> None:
    """The one case where repeating ourselves is the point."""
    asked = review(last_asked_at=NOW - dt.timedelta(hours=6), asked_count=1)
    assert (
        refusal(loop(due="2026-11-21"), asked, now=NOW, today=TODAY) is None
    )


def test_a_loop_goes_dormant_rather_than_nagging_forever() -> None:
    stale = loop(days_open=DORMANT_AFTER_DAYS[LoopSide.THEIRS] + 1)
    assert refusal(stale, None, now=NOW, today=TODAY) == REFUSED_DORMANT


def test_a_second_conversation_wakes_a_dormant_loop() -> None:
    """Dormancy says "no new signal", so a new signal ends it at once."""
    revived = loop(
        days_open=DORMANT_AFTER_DAYS[LoopSide.THEIRS] + 1, mentions=2
    )
    assert refusal(revived, None, now=NOW, today=TODAY) is None


def test_the_dormancy_window_differs_by_side() -> None:
    """What somebody else owes gets longest: the silence is the signal."""
    assert (
        DORMANT_AFTER_DAYS[LoopSide.THEIRS]
        > DORMANT_AFTER_DAYS[LoopSide.MINE]
        > DORMANT_AFTER_DAYS[LoopSide.UNATTRIBUTED]
    )


# --- the card --------------------------------------------------------------


def test_a_card_names_who_what_when_and_why() -> None:
    card = build_card(
        loop(days_open=6, due="2026-11-18", overdue=True), None, today=TODAY
    )
    assert card.question == "Did Pulkit send the compliance forms?"
    assert "Pulkit took it on" in card.context
    assert "Sat 14 Nov" in card.context
    assert "2 days overdue" in card.context


def test_each_side_is_worded_for_who_is_being_asked() -> None:
    mine = build_card(loop(side=LoopSide.MINE), None, today=TODAY)
    shared = build_card(loop(side=LoopSide.SHARED), None, today=TODAY)
    nobody = build_card(
        loop(side=LoopSide.UNATTRIBUTED, counterparty=None), None, today=TODAY
    )

    assert mine.question.startswith("Did you ")
    assert shared.question.startswith("Has anyone ")
    assert "nobody took it on" in nobody.context


def test_a_card_claims_only_what_the_records_hold() -> None:
    """"No follow-up since" is a statement about our records, worded as one.

    Not "they forgot", not "they are avoiding it" - both of which a model
    writing this sentence would reach for, and neither of which we know.
    """
    card = build_card(loop(days_open=20), None, today=TODAY)
    assert "no follow-up since" in card.context
    lowered = f"{card.question} {card.context}".lower()
    assert "forgot" not in lowered
    assert "ignor" not in lowered


def test_a_card_fits_a_notification() -> None:
    long_title = "Send the revised compliance forms to the regulator " * 3
    card = build_card(
        loop(title=long_title.strip(), project="Investor pitch programme"),
        None,
        today=TODAY,
    )
    assert len(card.question) + len(card.context) <= MAX_CARD_CHARS


def test_shortening_takes_the_context_not_the_subject() -> None:
    """A card without its "why now" is still a card. Without who and what it
    is noise."""
    card = build_card(
        loop(
            title="Send the revised compliance forms to the state regulator",
            project=(
                "The regulatory readiness programme for the second funding "
                "round, including the enclosure revision"
            ),
            days_open=30,
        ),
        None,
        today=TODAY,
    )
    assert card.question == (
        "Did Pulkit send the revised compliance forms to the state regulator?"
    )
    assert card.context.endswith("…")


def test_a_proper_noun_keeps_its_capital() -> None:
    card = build_card(loop(title="NDA review for Pulkit"), None, today=TODAY)
    assert "NDA review" in card.question


# --- the day's budget ------------------------------------------------------


def test_at_most_three_cards_a_day() -> None:
    loops = [
        loop(f"task-{i}", due="2026-11-15", overdue=True) for i in range(9)
    ]
    queue = select_cards(loops, {}, now=NOW, today=TODAY)
    assert len(queue.cards) == 3
    assert queue.held_back == 6


def test_imminent_beats_merely_valuable() -> None:
    urgent = loop("task-urgent", due="2026-11-21", mentions=1)
    valuable = loop("task-valuable", days_open=10, mentions=4)
    queue = select_cards([valuable, urgent], {}, now=NOW, today=TODAY, slots=1)
    assert [card.task_id for card in queue.cards] == ["task-urgent"]


def test_a_tie_goes_to_chasing_someone_else() -> None:
    """Their commitment is the thing a user cannot check from memory; the
    user's own is already in front of them.

    Constructed as a genuine tie, because a THEIRS loop normally outscores a
    MINE one anyway - it earns a point for having somebody to chase. Side
    rank only ever decides a draw, and before `task_id`, so the queue does
    not reorder itself between two calls on the same data.
    """
    theirs = loop("task-b-theirs", side=LoopSide.THEIRS, due="2026-11-18", overdue=True)
    mine = loop(
        "task-a-mine",
        side=LoopSide.MINE,
        due="2026-11-18",
        overdue=True,
        mentions=2,
        counterparty=None,
    )
    assert value_of(theirs, today=TODAY)[0] == value_of(mine, today=TODAY)[0]

    queue = select_cards([mine, theirs], {}, now=NOW, today=TODAY, slots=1)
    assert queue.cards[0].task_id == "task-b-theirs"


def test_the_order_is_stable_across_calls() -> None:
    loops = [loop(f"task-{i}", days_open=20) for i in range(6)]
    first = select_cards(loops, {}, now=NOW, today=TODAY)
    second = select_cards(list(reversed(loops)), {}, now=NOW, today=TODAY)
    assert [c.task_id for c in first.cards] == [c.task_id for c in second.cards]


def test_an_empty_day_says_why_it_is_empty() -> None:
    """A surface that silently shows nothing is indistinguishable from a
    broken one."""
    queue = select_cards(
        [
            loop("task-1", days_open=90),
            loop("task-2", side=LoopSide.UNATTRIBUTED, counterparty=None),
        ],
        {},
        now=NOW,
        today=TODAY,
    )
    assert queue.cards == []
    assert queue.refusals == {REFUSED_DORMANT: 1, REFUSED_LOW_VALUE: 1}


# --- the service: asking, answering, and not asking again ------------------


from app.models.review import ReviewAnswer  # noqa: E402
from app.models.tasks import Task, TaskStatus  # noqa: E402
from app.repositories.json_repo import JsonRepository  # noqa: E402
from app.services.review import ReviewService, SNOOZE_DAYS  # noqa: E402
from app.services.tasks import TaskService  # noqa: E402


@pytest.fixture
def tasks_repo(tmp_path) -> JsonRepository[Task]:
    return JsonRepository(tmp_path / "tasks.json", Task)


@pytest.fixture
def reviews_repo(tmp_path) -> JsonRepository[LoopReview]:
    return JsonRepository(tmp_path / "loop_reviews.json", LoopReview)


@pytest.fixture
def service(reviews_repo, tasks_repo) -> ReviewService:
    return ReviewService(reviews=reviews_repo, tasks=TaskService(tasks=tasks_repo))


async def seed_task(repo, *, task_id: str = "task-1", days_open: int = 5) -> Task:
    """One overdue commitment somebody else made.

    Anchored to the real clock, not to this module's `NOW`: the service reads
    the wall clock, and a task seeded relative to a fixed date would be
    thousands of days old and refused as dormant. The pure tests above fix
    the clock instead, which is the point of keeping that half pure.
    """
    opened = dt.datetime.now(dt.UTC) - dt.timedelta(days=days_open)
    task = await repo.put(
        Task(
            id=task_id,
            user_id="manan",
            title="Send the compliance forms",
            owner="Pulkit",
            act=SpeechAct.COMMITMENT,
            created_at=opened,
            updated_at=opened,
            due_date=(opened + dt.timedelta(days=2)).date(),
            due_resolution=DateResolution.CONFIDENT,
            source_session_ids=["session-1"],
        )
    )
    return task


async def test_a_card_is_offered_then_falls_quiet(service, tasks_repo) -> None:
    await seed_task(tasks_repo)

    first = await service.queue(user_id="manan")
    assert [card.task_id for card in first.cards] == ["task-1"]

    await service.mark_asked(user_id="manan", task_ids=["task-1"])
    second = await service.queue(user_id="manan")
    assert second.cards == []
    assert second.refusals == {REFUSED_COOLDOWN: 1}


async def test_reading_the_queue_does_not_burn_the_cooldown(
    service, tasks_repo
) -> None:
    """A client that prefetches or re-renders must not silence a card the
    user never saw."""
    await seed_task(tasks_repo)

    for _ in range(3):
        queue = await service.queue(user_id="manan")
        assert len(queue.cards) == 1


async def test_done_completes_the_task_and_nothing_else(
    service, tasks_repo
) -> None:
    """There is one answer to "is this done", and it lives on the task."""
    await seed_task(tasks_repo)

    review_row = await service.answer(
        user_id="manan", task_id="task-1", answer=ReviewAnswer.DONE
    )

    task = await tasks_repo.get("task-1")
    assert task.status is TaskStatus.DONE
    assert task.completed_at is not None
    # The task leaving PENDING is what removes the loop; no review state
    # duplicates that fact.
    assert review_row.state is ReviewState.PENDING
    assert (await service.queue(user_id="manan")).cards == []


async def test_remind_me_holds_it_for_two_days(service, tasks_repo) -> None:
    await seed_task(tasks_repo)

    row = await service.answer(
        user_id="manan", task_id="task-1", answer=ReviewAnswer.REMIND
    )
    assert row.state is ReviewState.SNOOZED
    assert row.snoozed_until is not None
    held = (row.snoozed_until - dt.datetime.now(dt.UTC)).days
    assert held == SNOOZE_DAYS - 1  # a whole-day count of a part-day span


async def test_dropping_records_what_it_was_dropped_at(
    service, tasks_repo
) -> None:
    """Snapshotting the mention count is what lets a genuine re-mention be
    told apart from the same stale row coming round again."""
    await seed_task(tasks_repo)

    row = await service.answer(
        user_id="manan", task_id="task-1", answer=ReviewAnswer.DROP
    )
    assert row.state is ReviewState.DROPPED
    assert row.dropped_at is not None
    assert row.dropped_at_mentions == 1

    queue = await service.queue(user_id="manan")
    assert queue.cards == []
    assert queue.refusals == {REFUSED_TERMINAL: 1}


async def test_answering_twice_updates_one_row(service, tasks_repo, reviews_repo) -> None:
    await seed_task(tasks_repo)

    await service.answer(
        user_id="manan", task_id="task-1", answer=ReviewAnswer.REMIND
    )
    await service.answer(
        user_id="manan", task_id="task-1", answer=ReviewAnswer.DROP
    )

    rows = await reviews_repo.list(user_id="manan")
    assert len(rows) == 1
    assert rows[0].state is ReviewState.DROPPED
    # The snooze is cleared, not left behind as a stale date.
    assert rows[0].snoozed_until is None


async def test_a_review_does_not_outlive_its_task(
    service, tasks_repo, reviews_repo
) -> None:
    await seed_task(tasks_repo)
    await service.answer(
        user_id="manan", task_id="task-1", answer=ReviewAnswer.DROP
    )
    assert len(await reviews_repo.list()) == 1

    await tasks_repo.delete("task-1")
    assert await service.purge_orphans() == 1
    assert await reviews_repo.list() == []


async def test_one_users_answers_do_not_affect_another(
    service, tasks_repo
) -> None:
    await seed_task(tasks_repo, task_id="task-1")
    other = await seed_task(tasks_repo, task_id="task-2")
    other.user_id = "pulkit"
    await tasks_repo.put(other)

    await service.answer(
        user_id="manan", task_id="task-1", answer=ReviewAnswer.DROP
    )

    assert (await service.queue(user_id="manan")).cards == []
    assert len((await service.queue(user_id="pulkit")).cards) == 1


# --- seventy days ----------------------------------------------------------


async def test_a_loop_nobody_answers_is_asked_a_bounded_number_of_times(
    service, tasks_repo, monkeypatch
) -> None:
    """Replay ten weeks of an unanswered loop.

    The failure this guards against is the one that only appears over time:
    a card that is eligible today and eligible tomorrow becomes a daily
    notification about a three-week-old promise. Between the re-ask cooldown
    and the dormancy window the total is small and bounded, and it falls
    silent on its own without anyone pressing "stop asking".
    """
    opened = dt.datetime(2026, 9, 1, 9, 0, tzinfo=dt.UTC)
    await tasks_repo.put(
        Task(
            id="task-1",
            user_id="manan",
            title="Send the compliance forms",
            owner="Pulkit",
            act=SpeechAct.COMMITMENT,
            created_at=opened,
            updated_at=opened,
            source_session_ids=["session-1"],
        )
    )

    asked_on: list[dt.date] = []
    for day in range(70):
        clock = opened + dt.timedelta(days=day, hours=1)
        monkeypatch.setattr("app.services.review.utc_now", lambda c=clock: c)
        monkeypatch.setattr("app.services.tasks.utc_now", lambda c=clock: c)

        queue = await service.queue(user_id="manan")
        if queue.cards:
            asked_on.append(clock.date())
            await service.mark_asked(
                user_id="manan", task_ids=[c.task_id for c in queue.cards]
            )

    # Asked a handful of times in the first fortnight, then never again.
    assert 1 <= len(asked_on) <= 5, asked_on
    assert all(
        (when - opened.date()).days <= DORMANT_AFTER_DAYS[LoopSide.THEIRS] + 1
        for when in asked_on
    ), asked_on
    # And no two in the same cooldown window.
    gaps = [
        (b - a).days for a, b in zip(asked_on, asked_on[1:], strict=False)
    ]
    assert all(gap >= 2 for gap in gaps), asked_on


def test_a_long_overdue_loop_stops_re_arming_the_cooldown() -> None:
    """Otherwise a six-week-old deadline earns a card every single day.

    It keeps its overdue score and its place in the ranking. What it loses is
    the right to bypass the cooldown, which belongs to a deadline that is
    actually now.
    """
    asked = review(last_asked_at=NOW - dt.timedelta(hours=6), asked_count=4)
    stale = loop(due="2026-10-05", overdue=True, days_open=9)

    assert "overdue" in value_of(stale, today=TODAY)[1]
    assert refusal(stale, asked, now=NOW, today=TODAY) == REFUSED_COOLDOWN
