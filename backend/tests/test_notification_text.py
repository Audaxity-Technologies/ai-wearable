"""What the push notification says.

"2 actions waiting for your approval" is a number. If somebody has just
agreed to be somewhere at five o'clock, the five o'clock is the thing they
care about, and they should not have to open the app to discover that the
app noticed it. These tests are about the words, because the words are the
whole feature.
"""

from __future__ import annotations

from app.models.actions import Action, ActionType
from app.services.briefing import BriefingService


def make_action(
    title: str,
    *,
    date: str | None = None,
    time: str | None = None,
    needs_clarification: bool = False,
    action_type: ActionType = ActionType.REMINDER,
) -> Action:
    payload: dict[str, str] = {}
    if date:
        payload["date"] = date
    if time:
        payload["time"] = time
    return Action(
        user_id="manan",
        type=action_type,
        title=title,
        payload=payload,
        source_session_id="s1",
        source_quote="...",
        reason="because",
        needs_clarification=needs_clarification,
    )


def test_a_timed_action_leads_with_what_and_when() -> None:
    title, body = BriefingService._describe(  # noqa: SLF001
        1, [make_action("Interview", date="2026-11-27", time="17:00")]
    )
    assert title == "Interview"
    assert "2026-11-27" in body
    assert "17:00" in body
    assert "alarm" in body.lower()


def test_the_soonest_timed_action_wins() -> None:
    actions = [
        make_action("Later thing", date="2026-11-28", time="09:00"),
        make_action("Sooner thing", date="2026-11-27", time="17:00"),
    ]
    title, body = BriefingService._describe(2, actions)  # noqa: SLF001
    assert title == "Sooner thing"
    assert "1 more waiting" in body


def test_an_ambiguous_time_says_so() -> None:
    title, body = BriefingService._describe(  # noqa: SLF001
        1,
        [
            make_action(
                "Interview",
                date="2026-11-26",
                time="05:00",
                needs_clarification=True,
            )
        ],
    )
    assert "not clear" in body


def test_a_confident_time_does_not_warn() -> None:
    _title, body = BriefingService._describe(  # noqa: SLF001
        1, [make_action("Interview", date="2026-11-27", time="17:00")]
    )
    assert "not clear" not in body


def test_an_action_with_a_day_but_no_hour_is_not_an_alarm() -> None:
    # Nothing to set an alarm for, so do not promise one.
    title, body = BriefingService._describe(  # noqa: SLF001
        1, [make_action("Send the contract", date="2026-11-27")]
    )
    assert title == "Conversation processed"
    assert "alarm" not in body.lower()


def test_untimed_actions_fall_back_to_a_count() -> None:
    title, body = BriefingService._describe(  # noqa: SLF001
        2, [make_action("Something"), make_action("Else")]
    )
    assert title == "Conversation processed"
    assert "2 actions" in body


def test_no_actions_passed_still_produces_a_count() -> None:
    # The caller may not have them to hand; the old behaviour must survive.
    title, body = BriefingService._describe(3, [])  # noqa: SLF001
    assert title == "Conversation processed"
    assert "3 actions" in body


def test_one_action_reads_singular() -> None:
    _title, body = BriefingService._describe(1, [])  # noqa: SLF001
    assert "1 action waiting" in body


def test_a_calendar_event_is_offered_too() -> None:
    # The type does not decide this - having an hour does. A confident
    # commitment becomes a calendar_event, and it is the MOST alarm-worthy
    # thing the app produces.
    title, body = BriefingService._describe(  # noqa: SLF001
        1,
        [
            make_action(
                "Meeting",
                date="2026-11-27",
                time="15:00",
                action_type=ActionType.CALENDAR_EVENT,
            )
        ],
    )
    assert title == "Meeting"
    assert "alarm" in body.lower()
