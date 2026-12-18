"""Deadlines the way they are said in India. Thursday 17 December 2026."""

from __future__ import annotations

import datetime as dt

import pytest

from app.core.dates import resolve_due
from app.models.analysis import DateResolution

ANCHOR = dt.datetime(2026, 12, 17, 18, 0, tzinfo=dt.timezone(dt.timedelta(hours=5, minutes=30)))
SURE, ASK = DateResolution.CONFIDENT, DateResolution.AMBIGUOUS


@pytest.mark.parametrize(("said", "day", "clock", "how"), [
    ("कल सुबह 9 बजे", 18, "09:00", SURE),
    ("कल तक", 18, None, SURE),
    ("परसों शाम 5 बजे तक", 19, "17:00", SURE),
    ("आज रात 8 बजे", 17, "20:00", SURE),
    ("शुक्रवार तक", 18, None, SURE),
    ("somvar ko", 21, None, SURE),
    ("सोमवार को शाम साढ़े पाँच बजे", 21, "17:30", SURE),
    ("kal subah sadhe 9 baje", 18, "09:30", SURE),
    ("kal shaam sawa chhe baje", 18, "18:15", SURE),
    ("kal shaam paune 6 baje", 18, "17:45", SURE),
    ("aaj dopahar dhai baje", 17, "14:30", SURE),
    ("kal dopahar dedh baje", 18, "13:30", SURE),
    ("kal subah 10:15 baje", 18, "10:15", SURE),
    ("do din mein", 19, None, SURE),
    ("3 दिन में", 20, None, SURE),
    ("25 tareekh ko", 25, None, SURE),
    ("25 दिसंबर", 25, None, SURE),
    # The app asks about these rather than ringing at the wrong hour.
    ("कल 2 बजे", 18, "02:00", ASK),
    ("kal raat 2 baje", 18, "02:00", ASK),
    ("aaj raat 12 baje", 17, "00:00", ASK),
    ("kal shaam", 18, None, ASK),
    ("agle hafte", None, None, ASK),
    ("अगले महीने", None, None, ASK),
    ("12 at night tomorrow", 18, "00:00", ASK),
])
def test_said_in_india(said, day, clock, how):
    got = resolve_due(said, ANCHOR)
    assert (got.date.day if got.date else None) == day
    assert (f"{got.time:%H:%M}" if got.time else None) == clock
    assert got.resolution is how


def test_a_day_already_gone_this_month_is_next_month():
    assert resolve_due("5 tareekh tak", ANCHOR).date == dt.date(2027, 1, 5)


def test_english_is_untouched():
    assert resolve_due("by Friday", ANCHOR).date == dt.date(2026, 12, 18)
    assert resolve_due("this week", ANCHOR).resolution is ASK
    assert resolve_due("is it done", ANCHOR).date is None
