"""Follow-ups reaching the one place a person reliably reads.

Noticings - a promise nothing has mentioned in weeks, an ask nobody
answered - were already computed and shown inside the app. Inside the app is
where they are seen only by someone who opens the app and scrolls to them,
which is not the person who needed reminding.

The morning notification is the surface that actually arrives, so the most
useful of them ride along. The risk is the obvious one: a notification that
lists everything that has gone quiet is one people swipe away, taking the
overdue dates with it. Most of these are about restraint.
"""

from __future__ import annotations

import datetime as dt

from app.services.briefing import BRIEFING_FOLLOW_UPS, Briefing

TODAY = dt.date(2026, 12, 14)


def briefing(**kwargs) -> Briefing:
    return Briefing(
        user_id="u1",
        local_date=TODAY,
        greeting="Morning",
        **kwargs,
    )


def test_a_quiet_promise_reaches_the_notification() -> None:
    brief = briefing(follow_ups=["Send Pulkit the invoice"])
    assert "Gone quiet: Send Pulkit the invoice" in brief.body()


def test_follow_ups_are_counted_in_the_headline() -> None:
    brief = briefing(follow_ups=["one", "two"])
    assert "2 gone quiet" in brief.headline()


def test_dated_work_is_said_first() -> None:
    # A date is actionable this morning; a three-week silence is not.
    brief = briefing(overdue=["Pay the bill"], follow_ups=["Chase the quote"])
    lines = brief.body().splitlines()
    assert lines[0].startswith("Overdue:")
    assert any(line.startswith("Gone quiet:") for line in lines[1:])


def test_at_most_two_quiet_things_are_listed() -> None:
    brief = briefing(follow_ups=["a", "b", "c", "d"])
    listed = [l for l in brief.body().splitlines() if l.startswith("Gone quiet:")]
    assert len(listed) == 2


def test_the_ones_not_listed_are_still_counted() -> None:
    # Saying "and 2 more" is honest; silently dropping them is not.
    brief = briefing(follow_ups=["a", "b", "c", "d"])
    assert "and 2 more" in brief.body()


def test_a_briefing_with_only_follow_ups_is_not_empty() -> None:
    # Otherwise the one case this feature exists for sends nothing.
    assert not briefing(follow_ups=["Chase the quote"]).is_empty


def test_a_briefing_with_nothing_at_all_is_still_empty() -> None:
    assert briefing().is_empty


def test_the_notification_cap_is_well_below_the_in_app_cap() -> None:
    from app.models.noticing import MAX_NOTICINGS

    assert BRIEFING_FOLLOW_UPS < MAX_NOTICINGS
