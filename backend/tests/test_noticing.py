"""Noticing things, and mostly not saying them.

The ranking is the product here, so it gets the scrutiny. Two properties
matter more than the individual rules:

- the list is CAPPED, and the cap survives a bad week
- nothing is noticed twice, however many rules it trips

Both exist because this codebase has already shipped the alternative: an
approval queue at roughly one card per minute of speech, 43% rejected,
34 of 36 tasks cleared by hand. A list nobody can finish is a list nobody
reads.
"""

from __future__ import annotations

import datetime as dt

import pytest

from app.models.analysis import SpeechAct
from app.models.noticing import NoticingKind
from app.models.people import PersonSummary
from app.services.loops import LoopSide, OpenLoop, OpenLoopLedger
from app.services.noticing import build_noticings, build_prep_brief

NOW = dt.datetime(2026, 11, 26, 18, 0, tzinfo=dt.UTC)
TODAY = NOW.date()


def loop(
    title: str,
    *,
    side: LoopSide = LoopSide.MINE,
    days_quiet: int = 0,
    days_open: int | None = None,
    due: dt.date | None = None,
    overdue: bool = False,
    sessions: int = 1,
    counterparty: str | None = None,
    quote: str | None = "I'll handle it.",
) -> OpenLoop:
    last = NOW - dt.timedelta(days=days_quiet)
    opened = NOW - dt.timedelta(days=days_open if days_open is not None else days_quiet)
    return OpenLoop(
        task_id=f"t-{title}",
        title=title,
        side=side,
        act=SpeechAct.COMMITMENT,
        counterparty=counterparty,
        opened_at=opened,
        last_mentioned_at=last,
        mention_sessions=sessions,
        quote=quote,
        due_date=due,
        is_overdue=overdue,
        days_open=max(0, (NOW.date() - opened.date()).days),
    )


def ledger_of(**kwargs) -> OpenLoopLedger:
    return OpenLoopLedger(**kwargs)


def person(
    name: str,
    *,
    sessions: int = 5,
    first_days_ago: int = 60,
    last_days_ago: int = 30,
    is_self: bool = False,
) -> PersonSummary:
    return PersonSummary(
        id=f"p-{name}",
        canonical_name=name,
        is_self=is_self,
        session_count=sessions,
        mention_count=sessions,
        first_seen=NOW - dt.timedelta(days=first_days_ago),
        last_seen=NOW - dt.timedelta(days=last_days_ago),
    )


# --- the cap -------------------------------------------------------------


def test_a_terrible_week_still_returns_a_short_list() -> None:
    """The one property that decides whether this ships.

    Twenty neglected commitments must not produce twenty notifications.
    The whole lesson of the approval queue is that volume destroys the
    signal it is made of.
    """
    loops = [
        loop(f"thing {index}", days_quiet=20, overdue=True, due=TODAY - dt.timedelta(days=index + 1))
        for index in range(20)
    ]
    result = build_noticings(ledger_of(owed_by_me=loops), [], now=NOW)

    assert len(result.noticings) == 5
    # ...and it says so, rather than implying this is everything.
    assert result.considered == 20


def test_a_quiet_week_returns_what_little_there_is() -> None:
    # The cap is a ceiling, not a quota: nothing is padded to reach it.
    result = build_noticings(
        ledger_of(owed_by_me=[loop("Send the contract", days_quiet=9)]),
        [],
        now=NOW,
    )
    assert len(result.noticings) == 1


def test_nothing_to_notice_is_an_empty_list_not_an_excuse() -> None:
    result = build_noticings(ledger_of(), [], now=NOW)
    assert result.noticings == []
    assert result.considered == 0


def test_one_commitment_is_noticed_once_however_many_rules_it_trips() -> None:
    """Overdue AND quiet AND raised four times is still one thing.

    Showing it three times would spend three fifths of the only attention
    this screen gets on a single task.
    """
    busy = loop(
        "Send the contract",
        days_quiet=30,
        overdue=True,
        due=TODAY - dt.timedelta(days=30),
        sessions=4,
    )
    result = build_noticings(ledger_of(owed_by_me=[busy]), [], now=NOW)

    assert len(result.noticings) == 1


# --- what gets noticed ---------------------------------------------------


def test_an_overdue_promise_outranks_everything() -> None:
    result = build_noticings(
        ledger_of(
            owed_by_me=[
                loop("Quiet thing", days_quiet=20),
                loop(
                    "Overdue thing",
                    overdue=True,
                    due=TODAY - dt.timedelta(days=2),
                ),
            ]
        ),
        [person("Pulkit", last_days_ago=40)],
        now=NOW,
    )
    assert result.noticings[0].title.startswith("“Overdue thing”")


def test_something_due_soon_is_mentioned_before_it_is_late() -> None:
    result = build_noticings(
        ledger_of(owed_by_me=[loop("Interview", due=TODAY + dt.timedelta(days=1))]),
        [],
        now=NOW,
    )
    assert result.noticings[0].kind is NoticingKind.DUE_SOON
    assert "tomorrow" in result.noticings[0].title


def test_a_dated_task_far_off_is_not_noticed() -> None:
    # The user can see it coming. Saying so is noise.
    result = build_noticings(
        ledger_of(owed_by_me=[loop("Exam", due=TODAY + dt.timedelta(days=20))]),
        [],
        now=NOW,
    )
    assert result.noticings == []


def test_what_somebody_else_owes_is_noticed_too() -> None:
    """The thing people are worst at chasing, because asking twice feels
    rude - which is exactly why an assistant should do it."""
    result = build_noticings(
        ledger_of(
            owed_to_me=[
                loop(
                    "Send the quote",
                    side=LoopSide.THEIRS,
                    counterparty="Pulkit",
                    days_quiet=12,
                )
            ]
        ),
        [],
        now=NOW,
    )
    found = result.noticings[0]
    assert found.kind is NoticingKind.UNANSWERED_ASK
    assert "Pulkit" in found.title
    assert "Pulkit" in found.suggestion


def test_your_own_word_is_raised_sooner_than_someone_elses() -> None:
    # Six days is past the threshold for yours and not for theirs. An
    # assistant should be readier to remind you of your promise than to
    # chase somebody on your behalf.
    mine = build_noticings(
        ledger_of(owed_by_me=[loop("Mine", days_quiet=6)]), [], now=NOW
    )
    theirs = build_noticings(
        ledger_of(
            owed_to_me=[
                loop("Theirs", side=LoopSide.THEIRS, counterparty="P", days_quiet=6)
            ]
        ),
        [],
        now=NOW,
    )
    assert len(mine.noticings) == 1
    assert theirs.noticings == []


def test_something_raised_again_and_again_is_the_pattern_worth_naming() -> None:
    result = build_noticings(
        ledger_of(owed_by_me=[loop("Go to the gym", sessions=4, days_quiet=1)]),
        [],
        now=NOW,
    )
    assert result.noticings[0].kind is NoticingKind.DRIFTING
    assert "4 times" in result.noticings[0].title


# --- people --------------------------------------------------------------


def test_a_relationship_is_measured_against_its_own_rhythm() -> None:
    """A fixed cutoff nags about the monthly friend and misses the daily
    colleague. The gap that matters is the one unusual FOR THEM."""
    # Spoke every ~5 days, silent 30. Notable.
    daily = person("Pulkit", sessions=13, first_days_ago=90, last_days_ago=30)
    # Spoke every ~45 days, silent 30. Entirely normal.
    rare = person("Priya", sessions=3, first_days_ago=120, last_days_ago=30)

    result = build_noticings(ledger_of(), [daily, rare], now=NOW)

    names = [n.person_name for n in result.noticings]
    assert "Pulkit" in names
    assert "Priya" not in names


def test_two_conversations_is_not_a_relationship() -> None:
    # Not enough history to call anything unusual.
    thin = person("Acquaintance", sessions=2, first_days_ago=60, last_days_ago=55)
    assert build_noticings(ledger_of(), [thin], now=NOW).noticings == []


def test_the_account_holder_is_never_noticed_as_quiet() -> None:
    me = person("Manan", sessions=20, first_days_ago=90, last_days_ago=40, is_self=True)
    assert build_noticings(ledger_of(), [me], now=NOW).noticings == []


def test_a_recent_silence_is_not_a_silence() -> None:
    fresh = person("Pulkit", sessions=10, first_days_ago=60, last_days_ago=3)
    assert build_noticings(ledger_of(), [fresh], now=NOW).noticings == []


# --- evidence ------------------------------------------------------------


def test_every_commitment_noticing_carries_what_was_said() -> None:
    result = build_noticings(
        ledger_of(owed_by_me=[loop("Send it", days_quiet=10)]), [], now=NOW
    )
    assert result.noticings[0].quotes == ["I'll handle it."]


def test_a_noticing_states_the_record_not_a_judgement() -> None:
    """"You have not mentioned this" is checkable. "You forgot" is not."""
    result = build_noticings(
        ledger_of(owed_by_me=[loop("Send it", days_quiet=10)]), [], now=NOW
    )
    text = (result.noticings[0].title + result.noticings[0].detail).lower()
    for accusation in ("forgot", "failed", "neglected", "should have"):
        assert accusation not in text


# --- prep brief ----------------------------------------------------------


def test_a_brief_separates_what_each_side_owes() -> None:
    theirs = loop(
        "Send the quote", side=LoopSide.THEIRS, counterparty="Pulkit", days_quiet=3
    )
    mine = loop("Send the spec", days_quiet=2)
    unrelated = loop("Book the dentist", days_quiet=2)

    brief = build_prep_brief(
        person("Pulkit"),
        ledger_of(owed_to_me=[theirs], owed_by_me=[mine, unrelated]),
        now=NOW,
        related_task_ids=frozenset({mine.task_id}),
        recent=["See you Thursday."],
    )

    assert [n.title for n in brief.they_owe] == ["Send the quote"]
    # Only the promise made in a conversation he was in.
    assert [n.title for n in brief.you_owe] == ["Send the spec"]
    assert brief.recent == ["See you Thursday."]


def test_a_brief_has_no_cap() -> None:
    # Pulled, not pushed: the user asked, at the one moment it cannot be
    # noise, so withholding would just be unhelpful.
    loops = [loop(f"thing {i}", side=LoopSide.THEIRS, counterparty="Pulkit") for i in range(9)]
    brief = build_prep_brief(
        person("Pulkit"), ledger_of(owed_to_me=loops), now=NOW
    )
    assert len(brief.they_owe) == 9


@pytest.mark.parametrize("limit", [1, 3, 10])
def test_the_limit_is_respected(limit: int) -> None:
    loops = [loop(f"thing {i}", days_quiet=20) for i in range(12)]
    result = build_noticings(
        ledger_of(owed_by_me=loops), [], now=NOW, limit=limit
    )
    assert len(result.noticings) == min(limit, 12)


# --- the bucket that was nearly skipped ----------------------------------


def test_a_dated_commitment_with_no_clear_owner_is_still_noticed() -> None:
    """83% of real commitments landed in this bucket.

    A date is a fact about the world whoever is doing it: "the clients
    meeting is today" is worth saying even when nobody was named. Skipping
    the bucket skipped almost everything.
    """
    result = build_noticings(
        ledger_of(
            unattributed=[loop("Clients meeting", side=LoopSide.UNATTRIBUTED, due=TODAY)]
        ),
        [],
        now=NOW,
    )
    assert len(result.noticings) == 1
    assert result.noticings[0].kind is NoticingKind.DUE_SOON
    assert "today" in result.noticings[0].title


def test_an_unowned_commitment_is_never_described_as_yours() -> None:
    """The ledger separates these precisely because nobody owns them, and
    that separation has to survive into the words."""
    result = build_noticings(
        ledger_of(
            unattributed=[
                loop(
                    "Liability test",
                    side=LoopSide.UNATTRIBUTED,
                    due=TODAY - dt.timedelta(days=3),
                    overdue=True,
                )
            ]
        ),
        [],
        now=NOW,
    )
    found = result.noticings[0]
    assert "you" not in found.detail.lower()
    assert "clearly named" in found.detail


def test_an_undated_unowned_commitment_is_left_alone() -> None:
    # No date and no owner is nothing we can say anything true about.
    # "This has gone quiet" would be asserting a person we do not have.
    result = build_noticings(
        ledger_of(
            unattributed=[
                loop("Something vague", side=LoopSide.UNATTRIBUTED, days_quiet=40)
            ]
        ),
        [],
        now=NOW,
    )
    assert result.noticings == []


def test_a_commitment_made_today_does_not_say_from_today() -> None:
    # "Meeting is today / From 26 Nov." reads as "from today", which
    # wastes the one line of detail the card has.
    result = build_noticings(
        ledger_of(owed_by_me=[loop("Meeting", due=TODAY, days_quiet=0)]),
        [],
        now=NOW,
    )
    assert result.noticings[0].detail == "Said earlier today."


def test_yesterday_is_said_as_yesterday() -> None:
    result = build_noticings(
        ledger_of(owed_by_me=[loop("Meeting", due=TODAY, days_quiet=1)]),
        [],
        now=NOW,
    )
    assert result.noticings[0].detail == "Said yesterday."
