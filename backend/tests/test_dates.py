"""Relative date resolution.

The anchor throughout is Thursday 2026-11-19 17:00 IST, matching the brief's
co-founder conversation, so "by Friday" and "tomorrow" have obvious answers.
"""

from __future__ import annotations

from datetime import date, datetime, time
from zoneinfo import ZoneInfo

import pytest

from app.core.dates import resolve_due
from app.models.analysis import DateResolution

IST = ZoneInfo("Asia/Kolkata")
#: A Thursday.
ANCHOR = datetime(2026, 11, 19, 17, 0, tzinfo=IST)


def test_anchor_is_a_thursday() -> None:
    assert ANCHOR.strftime("%A") == "Thursday"


@pytest.mark.parametrize(
    ("phrase", "expected"),
    [
        ("tomorrow", date(2026, 11, 20)),
        ("by tomorrow", date(2026, 11, 20)),
        ("today", date(2026, 11, 19)),
        ("yesterday", date(2026, 11, 18)),
        ("day after tomorrow", date(2026, 11, 21)),
        ("by Friday", date(2026, 11, 20)),
        ("on Monday", date(2026, 11, 23)),
        ("in 3 days", date(2026, 11, 22)),
        ("in two days", date(2026, 11, 21)),
        ("5 days from now", date(2026, 11, 24)),
        ("2026-12-01", date(2026, 12, 1)),
        ("November 21", date(2026, 11, 21)),
        ("Nov 21st", date(2026, 11, 21)),
        ("21 November", date(2026, 11, 21)),
    ],
)
def test_confident_dates(phrase: str, expected: date) -> None:
    result = resolve_due(phrase, ANCHOR)
    assert result.date == expected, phrase
    assert result.resolution is DateResolution.CONFIDENT, phrase


@pytest.mark.parametrize(
    "phrase",
    [
        "next week",
        "next month",
        "sometime next week",
        "end of the week",
        "soon",
        "asap",
        "in the coming week",
        "next Friday",  # genuinely ambiguous in English
        "this weekend",
        "at 5 PM",  # time without a date
    ],
)
def test_ambiguous_phrases_are_not_guessed(phrase: str) -> None:
    """The brief requires these to surface as 'needs date clarification'."""
    result = resolve_due(phrase, ANCHOR)
    assert result.resolution is DateResolution.AMBIGUOUS, phrase


@pytest.mark.parametrize("phrase", [None, "", "   ", "the report", "blah"])
def test_no_date_present(phrase: str | None) -> None:
    result = resolve_due(phrase, ANCHOR)
    assert result.resolution is DateResolution.NONE
    assert result.date is None


def test_weekday_spoken_on_that_weekday_is_ambiguous() -> None:
    """Said on a Thursday, 'by Thursday' could mean today or a week out."""
    result = resolve_due("by Thursday", ANCHOR)
    assert result.date == date(2026, 11, 19)
    assert result.resolution is DateResolution.AMBIGUOUS


def test_weekday_rolls_into_next_week() -> None:
    # Wednesday is before Thursday, so it must be next week's Wednesday.
    result = resolve_due("Wednesday", ANCHOR)
    assert result.date == date(2026, 11, 25)
    assert result.resolution is DateResolution.CONFIDENT


@pytest.mark.parametrize(
    ("phrase", "expected_date", "expected_time"),
    [
        ("tomorrow at 5 PM", date(2026, 11, 20), time(17, 0)),
        ("tomorrow at 5:30 pm", date(2026, 11, 20), time(17, 30)),
        ("Friday at 09:15", date(2026, 11, 20), time(9, 15)),
        ("tomorrow at noon", date(2026, 11, 20), time(12, 0)),
        # Whisper renders spoken "5 PM" as "5 p.m." - found in live testing.
        ("tomorrow at 5 p.m.", date(2026, 11, 20), time(17, 0)),
        ("tomorrow at 5 P.M.", date(2026, 11, 20), time(17, 0)),
        ("tomorrow at 9 a.m.", date(2026, 11, 20), time(9, 0)),
        ("tomorrow at 5:30 p.m.", date(2026, 11, 20), time(17, 30)),
    ],
)
def test_time_is_extracted_with_the_date(
    phrase: str, expected_date: date, expected_time: time
) -> None:
    result = resolve_due(phrase, ANCHOR)
    assert result.date == expected_date
    assert result.time == expected_time
    assert result.resolution is DateResolution.CONFIDENT


def test_vague_time_of_day_keeps_the_date_but_is_not_confident() -> None:
    """'Friday morning' pins the day, not the hour."""
    result = resolve_due("Friday morning", ANCHOR)
    assert result.date == date(2026, 11, 20)
    assert result.time is None
    assert result.resolution is DateResolution.AMBIGUOUS


def test_past_month_day_rolls_to_next_year() -> None:
    result = resolve_due("January 5", ANCHOR)
    assert result.date == date(2027, 1, 5)


def test_resolution_follows_the_users_timezone_not_utc() -> None:
    """Recorded 23:30 IST = 18:00 UTC. 'Tomorrow' must follow the user's day.

    Resolving against UTC here would return the wrong date, which is exactly
    the bug this module exists to prevent.
    """
    late_night = datetime(2026, 11, 19, 23, 30, tzinfo=IST)
    assert resolve_due("tomorrow", late_night).date == date(2026, 11, 20)

    utc_equivalent = late_night.astimezone(ZoneInfo("UTC"))
    assert utc_equivalent.date() == date(2026, 11, 19)
    assert resolve_due("tomorrow", utc_equivalent).date == date(2026, 11, 20)


# --- Hindi clock times -------------------------------------------------
#
# Added after the first real wear. The extractor copied "छे बजये" into
# due_raw correctly and this parser returned nothing, so a genuine
# commitment - an interview at six - landed with no time at all. A parser
# that knows "kal" but not "छे बजे" only looks finished.


@pytest.mark.parametrize(
    ("phrase", "hour"),
    [
        ("छे बजे", 6),
        # Exactly as Whisper transcribed it: "baje" misspelt.
        ("छे बजये", 6),
        ("आठ बजे", 8),
        ("6 baje", 6),
        ("chhe baje", 6),
        ("das baje", 10),
        ("barah baje", 12),
    ],
)
def test_a_hindi_clock_time_is_read(phrase: str, hour: int) -> None:
    resolved = resolve_due(phrase, ANCHOR)
    assert resolved.time == time(hour, 0)


def test_a_bare_hindi_hour_stays_ambiguous() -> None:
    # "छे बजे" is as ambiguous as a bare "at six". Turning an evening
    # interview into a morning one is the error that actually costs
    # something, so the app must ask rather than this guessing.
    resolved = resolve_due("छे बजे", ANCHOR)
    assert resolved.resolution is DateResolution.AMBIGUOUS


@pytest.mark.parametrize(
    ("phrase", "expected"),
    [
        ("subah 7 baje", time(7, 0)),
        ("सुबह 7 बजे", time(7, 0)),
        ("shaam ko 6 baje", time(18, 0)),
        ("शाम 6 बजे", time(18, 0)),
        ("raat 9 baje", time(21, 0)),
        ("dopahar 1 baje", time(13, 0)),
    ],
)
def test_a_hindi_part_of_day_fixes_the_half(
    phrase: str, expected: time
) -> None:
    assert resolve_due(phrase, ANCHOR).time == expected


def test_a_hindi_day_and_clock_time_together_are_confident() -> None:
    # The case from the real recording's shape: a day word and a clock
    # time in one Hinglish phrase.
    resolved = resolve_due("kal shaam 6 baje", ANCHOR)
    assert resolved.date == date(2026, 11, 20)
    assert resolved.time == time(18, 0)
    assert resolved.resolution is DateResolution.CONFIDENT


def test_an_hour_out_of_range_is_not_a_clock_time() -> None:
    # "25 baje" is not a time; it must not silently become one.
    assert resolve_due("25 baje", ANCHOR).time is None


def test_english_phrases_are_unaffected() -> None:
    # The Hindi branch runs before the English vague-time one, so guard
    # against it swallowing anything it should not.
    assert resolve_due("tomorrow 5pm", ANCHOR).time == time(17, 0)
    assert resolve_due("by Friday", ANCHOR).date == date(2026, 11, 20)
    assert resolve_due("this evening", ANCHOR).date == date(2026, 11, 19)


# --- Urdu script -------------------------------------------------------
#
# Hindi and Urdu are the same spoken language and Whisper chooses the
# script by ear. The same speaker on the same phone produced Devanagari in
# one session and "کل پانچ بجے" in the next, so a table that knows only
# Devanagari works about half the time - and the failures look random,
# which is worse than not working at all.


@pytest.mark.parametrize(
    ("phrase", "hour"),
    [
        ("پانچ بجے", 5),
        ("چھ بجے", 6),
        ("آٹھ بجے", 8),
        ("بارہ بجے", 12),
    ],
)
def test_an_urdu_clock_time_is_read(phrase: str, hour: int) -> None:
    assert resolve_due(phrase, ANCHOR).time == time(hour, 0)


@pytest.mark.parametrize(
    ("phrase", "expected"),
    [
        ("صبح سات بجے", time(7, 0)),
        ("شام پانچ بجے", time(17, 0)),
        ("رات نو بجے", time(21, 0)),
    ],
)
def test_an_urdu_part_of_day_fixes_the_half(
    phrase: str, expected: time
) -> None:
    assert resolve_due(phrase, ANCHOR).time == expected


@pytest.mark.parametrize(
    ("phrase", "offset"),
    [("کل", 1), ("آج", 0), ("پرسوں", 2)],
)
def test_urdu_day_words(phrase: str, offset: int) -> None:
    from datetime import timedelta

    resolved = resolve_due(phrase, ANCHOR)
    assert resolved.date == (ANCHOR.date() + timedelta(days=offset))


def test_the_phrase_from_the_real_recording() -> None:
    # Exactly what Whisper produced for "kal paanch baje": a day word and
    # a clock time, both in Urdu script, in one phrase.
    #
    # This asserted CONFIDENT when it was first written, and passed, and
    # was wrong - the speaker meant five in the EVENING. A test can lock a
    # bug in as easily as it can catch one, and a green suite says nothing
    # about whether the assertion was the right one to make. The day and
    # the hour are both read correctly; the half of the day is unknowable
    # from these words, so the verdict has to say so.
    resolved = resolve_due("کل پانچ بجے", ANCHOR)
    assert resolved.date == date(2026, 11, 20)
    assert resolved.time == time(5, 0)
    assert resolved.resolution is DateResolution.AMBIGUOUS


def test_a_clock_time_with_no_part_of_day_is_never_confident() -> None:
    """The dawn-alarm guard.

    A real recording said "کل پانچ بجے" - five o'clock tomorrow, meaning
    the evening. The date was certain and the hour was certain; which half
    of the day was not, and nothing in the words could settle it. Returning
    CONFIDENT 05:00 would put an alarm at dawn for an evening interview.
    """
    resolved = resolve_due("کل پانچ بجے", ANCHOR)
    assert resolved.date == date(2026, 11, 20)
    assert resolved.time == time(5, 0)
    assert resolved.resolution is DateResolution.AMBIGUOUS


def test_the_same_holds_in_devanagari() -> None:
    resolved = resolve_due("कल पांच बजे", ANCHOR)
    assert resolved.resolution is DateResolution.AMBIGUOUS


def test_a_part_of_day_makes_it_confident_again() -> None:
    # Say which half and there is nothing left to guess.
    resolved = resolve_due("کل شام پانچ بجے", ANCHOR)
    assert resolved.date == date(2026, 11, 20)
    assert resolved.time == time(17, 0)
    assert resolved.resolution is DateResolution.CONFIDENT


def test_an_english_am_pm_is_still_confident() -> None:
    # "5pm" says which half outright, so this must not be swept up by the
    # guard above.
    resolved = resolve_due("tomorrow 5pm", ANCHOR)
    assert resolved.time == time(17, 0)
    assert resolved.resolution is DateResolution.CONFIDENT


# --- a bare English hour -----------------------------------------------
#
# The same gap the Hindi clock had, in the other language. A real reminder
# came through as "Attend school tomorrow at 6" with no time at all,
# because every other rule wants "6pm" or "06:00" and nobody speaks like
# that. No time means no alarm offered, for the most ordinary phrasing
# there is.


@pytest.mark.parametrize(
    ("phrase", "hour"),
    [
        ("tomorrow at 6", 6),
        ("at 6", 6),
        ("by 5", 5),
        ("around 7", 7),
        ("about 9", 9),
        ("at 6 o'clock", 6),
        ("at 6 oclock", 6),
    ],
)
def test_a_bare_english_hour_is_read(phrase: str, hour: int) -> None:
    assert resolve_due(phrase, ANCHOR).time == time(hour, 0)


def test_a_bare_hour_is_ambiguous() -> None:
    # "at 6" says nothing about morning or evening, and a six o'clock
    # school run is not the same appointment as a six o'clock dinner.
    assert (
        resolve_due("tomorrow at 6", ANCHOR).resolution
        is DateResolution.AMBIGUOUS
    )


def test_a_24_hour_value_is_not_ambiguous() -> None:
    # "at 18" can only mean one thing.
    assert resolve_due("at 18", ANCHOR).time == time(18, 0)


@pytest.mark.parametrize(
    "phrase",
    [
        # Every one of these is a DATE with a number in it. A rule eager
        # enough to read "at 6" must not touch any of them.
        "in 6 days",
        "in 6 weeks",
        "6 November",
        "November 6",
        "in 2 months",
        "3 days from now",
    ],
)
def test_numbers_that_are_dates_are_left_alone(phrase: str) -> None:
    assert resolve_due(phrase, ANCHOR).time is None


@pytest.mark.parametrize(
    ("phrase", "expected"),
    [
        # The preposition is stripped as noise everywhere it carries
        # nothing, and kept only where it is the sole clue that a number
        # is a clock time.
        ("by Friday", date(2026, 11, 20)),
        ("on Monday", date(2026, 11, 23)),
        ("until Friday", date(2026, 11, 20)),
    ],
)
def test_prepositions_before_words_still_strip(
    phrase: str, expected: date
) -> None:
    assert resolve_due(phrase, ANCHOR).date == expected


# --- an hour with no preposition, beside a day word --------------------
#
# Not a phrasing people use so much as one the EXTRACTOR produces. Asked
# to copy the time expression verbatim it returned "4 tomorrow" for "I'm
# meeting Rohan at 4 tomorrow", dropping the "at" that the rule above
# needs, and the commitment arrived with a date and no time.


@pytest.mark.parametrize(
    "phrase",
    ["4 tomorrow", "tomorrow 4", "kal 4", "4 kal"],
)
def test_an_hour_beside_a_day_word_is_read(phrase: str) -> None:
    assert resolve_due(phrase, ANCHOR).time == time(4, 0)


def test_the_day_word_survives_the_hour_being_taken() -> None:
    # Stripping the whole match removed "tomorrow" along with the "4" and
    # left nothing for the date rules, so this resolved to four o'clock on
    # no particular day.
    resolved = resolve_due("4 tomorrow", ANCHOR)
    assert resolved.date == date(2026, 11, 20)
    assert resolved.time == time(4, 0)


def test_a_weekday_also_counts_as_a_day_word() -> None:
    resolved = resolve_due("Friday 7", ANCHOR)
    assert resolved.date == date(2026, 11, 20)
    assert resolved.time == time(7, 0)


@pytest.mark.parametrize(
    "phrase",
    [
        # A number beside a MONTH is a date, and must stay one.
        "4 November",
        "November 4",
        "21 November",
        "in 4 days",
        "4 weeks",
    ],
)
def test_a_number_beside_a_month_stays_a_date(phrase: str) -> None:
    assert resolve_due(phrase, ANCHOR).time is None


# --- "7 in the morning" ------------------------------------------------
#
# Common in speech and, unusually, self-disambiguating: the part of day
# says which half, so these are CONFIDENT where a bare "at 7" is not.
#
# The rule has to run before the vague "morning" rule, which otherwise
# matches the part of day, returns no clock time and throws the hour
# away. A real extracted item came through as "at 7 in the morning" with
# time=None for exactly that reason.


@pytest.mark.parametrize(
    ("phrase", "expected"),
    [
        ("7 in the morning", time(7, 0)),
        ("at 7 in the morning", time(7, 0)),
        ("8 in the evening", time(20, 0)),
        ("9 at night", time(21, 0)),
        ("9 in the night", time(21, 0)),
        ("2 in the afternoon", time(14, 0)),
        ("12 in the afternoon", time(12, 0)),
        ("7 o'clock in the evening", time(19, 0)),
    ],
)
def test_a_part_of_day_pins_the_hour(phrase: str, expected: time) -> None:
    assert resolve_due(phrase, ANCHOR).time == expected


def test_a_part_of_day_with_a_date_is_confident() -> None:
    # Nothing left to guess: the day is known and the half is stated.
    resolved = resolve_due("tomorrow at 7 in the morning", ANCHOR)
    assert resolved.date == date(2026, 11, 20)
    assert resolved.time == time(7, 0)
    assert resolved.resolution is DateResolution.CONFIDENT


def test_a_part_of_day_with_no_hour_is_still_vague() -> None:
    # "tomorrow morning" has no clock time in it and must not gain one.
    resolved = resolve_due("tomorrow morning", ANCHOR)
    assert resolved.date == date(2026, 11, 20)
    assert resolved.time is None
    assert resolved.resolution is DateResolution.AMBIGUOUS
