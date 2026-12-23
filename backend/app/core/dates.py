"""Deterministic resolution of relative date phrases.

The LLM returns the verbatim phrase ("by Friday"); this module turns it into a
date using the session's own start time and timezone. Date arithmetic is the
single most user-visible class of error in this product, so it lives in code
that can be unit-tested rather than in a prompt.

Guiding rule: when a phrase is genuinely ambiguous in English, return
AMBIGUOUS rather than guessing. The app then asks the user instead of silently
putting the wrong day on a calendar.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from app.models.analysis import DateResolution

WEEKDAYS: dict[str, int] = {
    "monday": 0,
    "mon": 0,
    "tuesday": 1,
    "tue": 1,
    "tues": 1,
    "wednesday": 2,
    "wed": 2,
    "thursday": 3,
    "thu": 3,
    "thurs": 3,
    "friday": 4,
    "fri": 4,
    "saturday": 5,
    "sat": 5,
    "sunday": 6,
    "sun": 6,
}

MONTHS: dict[str, int] = {
    "january": 1, "jan": 1,
    "february": 2, "feb": 2,
    "march": 3, "mar": 3,
    "april": 4, "apr": 4,
    "may": 5,
    "june": 6, "jun": 6,
    "july": 7, "jul": 7,
    "august": 8, "aug": 8,
    "september": 9, "sep": 9, "sept": 9,
    "october": 10, "oct": 10,
    "november": 11, "nov": 11,
    "december": 12, "dec": 12,
}

#: Hindi hour words, Devanagari and romanised, as Whisper actually writes
#: them. The spellings are deliberately generous: a transcript of speech is
#: not spelt consistently, and the first real recording produced "छे बजये"
#: - "baje" misspelt - which a strict table would have missed.
HINDI_HOURS: dict[str, int] = {
    "एक": 1, "ek": 1,
    "दो": 2, "do": 2,
    "तीन": 3, "teen": 3,
    "चार": 4, "char": 4, "chaar": 4,
    "पांच": 5, "पाँच": 5, "paanch": 5, "panch": 5,
    "छे": 6, "छह": 6, "छः": 6, "chhe": 6, "chhah": 6, "chah": 6,
    "सात": 7, "saat": 7,
    "आठ": 8, "aath": 8,
    "नौ": 9, "nau": 9,
    "दस": 10, "das": 10,
    "ग्यारह": 11, "gyarah": 11,
    "बारह": 12, "barah": 12,
    # Urdu script. Hindi and Urdu are the same spoken language, and Whisper
    # picks between the two scripts by ear: the same speaker, on the same
    # phone, produced Devanagari one minute and "پانچ بجے" the next. A table
    # that knows only Devanagari therefore works about half the time, which
    # is worse than not working, because the failures look random.
    "ایک": 1,
    "دو": 2,
    "تین": 3,
    "چار": 4,
    "پانچ": 5,
    "چھ": 6, "چھے": 6,
    "سات": 7,
    "آٹھ": 8,
    "نو": 9,
    "دس": 10,
    "گیارہ": 11,
    "بارہ": 12,
}

#: "o'clock" in Hindi, in the spellings Whisper produces.
_BAJE = r"(?:बजकर|बजये|बजे|बज|بجکر|بجے|بج|bajey|baje|baj)"

#: Which half of the day a Hindi time-of-day word means.
_HINDI_MERIDIEM: dict[str, str] = {
    "subah": "am", "सुबह": "am", "صبح": "am",
    "dopahar": "pm", "दोपहर": "pm", "دوپہر": "pm",
    "shaam": "pm", "शाम": "pm", "شام": "pm",
    "raat": "pm", "रात": "pm", "رات": "pm",
}

_NIGHT = frozenset({"raat", "रात", "رات"})

#: Leading words that carry no date information.
#
# The lookahead keeps the preposition when a bare number follows. "at 6"
# means six o'clock and the "at" is the only thing that says so - strip it
# and all that is left is "6", which could as easily be the sixth of the
# month. Everywhere else the word carries nothing: "by Friday" is Friday.
_LEADING_NOISE = re.compile(
    r"^(?:by|before|on|at|due|until|till|no later than|sometime|the)\s+"
    r"(?!\d{1,2}\s*$)"
)

_NUMBER_WORDS: dict[str, int] = {
    "a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5,
    "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
}


#: Hindi day words -> the English the rules below already understand. Whole
#: words only, matched by spaces: `\b` is wrong for Devanagari, whose vowel
#: signs are not letters to `re`.
_HINDI_DAYS: dict[str, str] = {
    spelling: english
    for english, spellings in {
        "tomorrow": "कल kal",
        "day after tomorrow": "परसों परसो parso parson",
        "today": "आज aaj",
        "monday": "सोमवार somvar somwar somvaar somwaar",
        "tuesday": "मंगलवार मंगल mangalvar mangalwar mangalvaar mangalwaar",
        "wednesday": "बुधवार बुध budhvar budhwar budhvaar budhwaar",
        "thursday": "गुरुवार गुरूवार वीरवार बृहस्पतिवार guruvar guruwar guruvaar guruwaar veervar",
        "friday": "शुक्रवार shukravar shukrawar shukravaar shukrawaar",
        "saturday": "शनिवार shanivar shaniwar shanivaar shaniwaar",
        "sunday": "रविवार इतवार संडे ravivar raviwar ravivaar raviwaar itvar itwar itvaar",
        "january": "जनवरी", "february": "फरवरी फ़रवरी", "march": "मार्च",
        "april": "अप्रैल", "may": "मई", "june": "जून", "july": "जुलाई",
        "august": "अगस्त", "september": "सितंबर सितम्बर", "october": "अक्टूबर अक्तूबर",
        "november": "नवंबर नवम्बर", "december": "दिसंबर दिसम्बर",
        "monday ": "मंडे", "friday ": "फ्राइडे फ़्राइडे", "saturday ": "सैटरडे",
        "tuesday ": "ट्यूज़डे ट्यूजडे", "wednesday ": "वेडनेसडे", "thursday ": "थर्सडे",
        "next": "अगले अगली अगला agle agli agla",
        "this": "इस is iss",
        "week": "हफ्ते हफ़्ते हफ्ता सप्ताह hafte hafta",
        "month": "महीने महीना mahine mahina",
        # "by": carries nothing once the day is known.
        "": "तक को tak ko",
    }.items()
    for spelling in spellings.split()
}

#: Before an hour: half past, quarter past, quarter to.
_QUARTERS = {
    "साढ़े": 30, "साढे": 30, "साड़े": 30, "sadhe": 30, "saadhe": 30, "sade": 30, "saade": 30,
    "सवा": 15, "sava": 15, "sawa": 15,
    "पौने": -15, "paune": -15, "pone": -15,
}
#: Hours with the half already inside the word.
_HALF_HOURS = {
    "डेढ़": (1, 30), "डेढ": (1, 30), "dedh": (1, 30), "derh": (1, 30),
    "ढाई": (2, 30), "dhai": (2, 30), "dhaai": (2, 30),
}


def part_of_day(text: str) -> str | None:
    """The one Hindi part of the day named in `text`. None when there is
    none, or when there are two and either could belong to the time."""
    found = {word for word in re.split(r"[\s,.।?!]+", text.lower()) if word in _HINDI_MERIDIEM}
    return found.pop() if len(found) == 1 else None


def _from_hindi(text: str) -> str:
    """Hindi day words in English; hours and times of day are left alone."""
    # The same letter can be one code point or two ("ढ़"), and a transcript
    # holds either.
    for whole, parts in (("ढ़", "ढ़"), ("ड़", "ड़"), ("फ़", "फ़"), ("ज़", "ज़")):
        text = text.replace(parts, whole)
    count = rf"(\d+|{'|'.join(sorted(HINDI_HOURS, key=len, reverse=True))})"
    units = {
        "day": "दिन|दिनों|din", "week": "हफ्ते|हफ़्ते|हफ्तों|hafte|hafton",
        "month": "महीने|महीनों|mahine|mahino",
    }
    for unit, words in units.items():
        match = re.search(
            rf"(?<!\S){count}\s+(?:{words})\s+(?:में|बाद|के अंदर|mein|me|baad|ke andar)(?!\S)",
            text,
        )
        if match:
            token = match.group(1)
            number = int(token) if token.isdigit() else HINDI_HOURS[token]
            text = _strip(text, match) + f" in {number} {unit}s"
    words = [_HINDI_DAYS.get(word, word) for word in text.split()]
    return re.sub(r"\s+", " ", " ".join(words)).strip()


@dataclass(frozen=True)
class ResolvedDate:
    date: date | None
    time: time | None
    resolution: DateResolution


def _clean(raw: str) -> str:
    text = raw.strip().lower().rstrip(".!?,;:")
    text = re.sub(r"\s+", " ", text)
    previous = None
    while previous != text:
        previous = text
        text = _LEADING_NOISE.sub("", text)
    return text.strip()


def _extract_time(text: str) -> tuple[time | None, str, bool]:
    """Pull a clock time out of `text`.

    Returns `(time, remaining_text, vague)`. `vague` marks words like "morning"
    that imply a time of day without pinning it down.
    """
    # 5pm / 5 pm / 5:30pm / 5.30 pm / 5 p.m. / 5 P.M.
    # The dotted form matters: Whisper transcribes spoken "5 PM" as "5 p.m.",
    # so a regex that only accepts "pm" silently loses the time.
    match = re.search(
        r"\b(\d{1,2})(?:[:.](\d{2}))?\s*([ap])\s*\.?\s*m\.?(?!\w)", text
    )
    if match:
        hour = int(match.group(1)) % 12
        minute = int(match.group(2) or 0)
        if match.group(3) == "p":
            hour += 12
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return time(hour, minute), _strip(text, match), False

    # 24-hour: 17:00
    match = re.search(r"\b(\d{1,2}):(\d{2})\b", text)
    if match:
        hour, minute = int(match.group(1)), int(match.group(2))
        if 0 <= hour <= 23 and 0 <= minute <= 59:
            return time(hour, minute), _strip(text, match), False

    match = re.search(r"\bnoon|midday\b", text)
    if match:
        return time(12, 0), _strip(text, match), False
    match = re.search(r"\bmidnight\b", text)
    if match:
        return time(0, 0), _strip(text, match), False

    # "7 in the morning", "8 in the evening", "9 at night".
    #
    # Extremely common in speech and, unusually, self-disambiguating: the
    # part of day says which half, so this is one of the few spoken forms
    # that is CONFIDENT rather than ambiguous.
    #
    # It has to run before the vague "morning" rule below, which would
    # otherwise match on the part of day, return no clock time at all,
    # and throw the hour away. That is what happened to a real item: the
    # extractor copied "at 7 in the morning" and the time came back None.
    match = re.search(
        # "the" is optional because "at night" is said without it, while
        # "in the morning" is said with it.
        r"\b(\d{1,2})\s*(?:o'?clock\s*)?(?:in|at)\s+(?:the\s+)?"
        r"(morning|afternoon|evening|night)\b",
        text,
    )
    if match:
        hour = int(match.group(1))
        part = match.group(2)
        if 1 <= hour <= 12:
            if part == "night" and hour == 12:
                return time(0, 0), _strip(text, match), True
            if part == "morning":
                hour = hour % 12
            elif hour != 12:
                hour = (hour % 12) + 12
            return time(hour, 0), _strip(text, match), False

    # "छे बजे", "6 baje", "shaam ko 6 baje" - a Hindi clock time.
    #
    # Added after the first real recording. The extractor did its half
    # correctly, copying "छे बजये" verbatim into due_raw, and this parser
    # returned nothing - so a genuine commitment landed with no time at
    # all. The Hindi DAY words were here since yesterday; the clock was
    # not, and a deadline parser that knows "kal" but not "छे बजे" only
    # looks finished.
    hour_names = "|".join(sorted(HINDI_HOURS, key=len, reverse=True))
    quarters = "|".join(sorted(_QUARTERS, key=len, reverse=True))
    halves = "|".join(sorted(_HALF_HOURS, key=len, reverse=True))
    match = re.search(
        rf"(?:(?<!\S)({quarters})\s+)?"
        rf"(?:(?<![\w:.])(\d{{1,2}})(?:[:.](\d{{2}}))?|(?<!\S)({hour_names}|{halves}))\s*{_BAJE}",
        text,
    )
    if match:
        quarter, digits, minutes, word = match.groups()
        if digits:
            hour, minute = int(digits), int(minutes or 0)
        elif word in _HALF_HOURS:
            hour, minute = _HALF_HOURS[word]
        else:
            hour, minute = HINDI_HOURS[word], 0
        if quarter:
            # "Paune chhe" is a quarter to six.
            shift = _QUARTERS[quarter]
            if shift < 0:
                hour, minute = (hour - 1) or 12, 60 + shift
            else:
                minute = shift
        if 1 <= hour <= 12 and minute < 60:
            # Which half of the day? Only a Hindi time-of-day word in the
            # same phrase can say. Without one, "छे बजे" is exactly as
            # ambiguous as a bare "at six" in English, and turning an
            # evening interview into a morning one is the error that
            # actually costs something.
            part = next(
                (
                    word
                    for word in _HINDI_MERIDIEM
                    if re.search(rf"(?<!\S){word}(?!\S)", text)
                ),
                None,
            )
            rest = _strip(text, match)
            if part in _NIGHT and (hour == 12 or hour <= 4):
                # "Raat 2 baje" is two in the morning. Which DAY that falls
                # on is another matter ("kal raat 2 baje"), so the app asks.
                return time(hour % 12, minute), rest, True
            if part and _HINDI_MERIDIEM[part] == "pm":
                return time((hour % 12) + 12, minute), rest, False
            if part:
                return time(hour % 12, minute), rest, False
            # No part of day given: return the hour but keep it vague, so
            # the app asks instead of inventing an AM or a PM.
            return time(hour, minute), rest, True

    # "एक 25 तक", "do 40 pe" - an hour in words, then the minutes as a
    # number, which is how "ek pachees" is written down. Only at the end of
    # the phrase or before a part of the day: "do 25 December" is not a time.
    match = re.search(
        rf"(?<!\S)({hour_names})\s+([0-5]\d)(?:\s+(?:पर|पे|pe|par|का|ka))*"
        rf"(?=\s*$|\s+(?:{'|'.join(_HINDI_MERIDIEM)})(?!\S))",
        text,
    )
    if match and HINDI_HOURS[match.group(1)] <= 12:
        hour, minute = HINDI_HOURS[match.group(1)], int(match.group(2))
        rest = _strip(text, match)
        part = next(
            (w for w in _HINDI_MERIDIEM if re.search(rf"(?<!\S){w}(?!\S)", text)),
            None,
        )
        if part is None or part in _NIGHT:
            return time(hour, minute), rest, True
        shift = 12 if _HINDI_MERIDIEM[part] == "pm" else 0
        return time(hour % 12 + shift, minute), rest, False

    # "at 6", "by 5", "around 7" - a bare English hour.
    #
    # The same gap the Hindi clock had, in the other language. A real
    # reminder came through as "Attend school tomorrow at 6" with no time
    # at all, because every rule above wants "6pm" or "06:00" and nobody
    # speaks like that. The hour is in the words; only the parser could
    # not see it.
    #
    # The preposition is required. A bare number is far too eager - "in 6
    # days", "6 November", "6 weeks" are all dates, not six o'clock - and
    # the lookahead throws out the rest.
    match = re.search(
        r"\b(?:at|by|around|about|before|till|until)\s+(\d{1,2})"
        r"(?!\s*(?:[:.]|\d|am|pm|a\.m|p\.m|st|nd|rd|th"
        r"|day|days|week|weeks|month|months|hour|hours|minute|minutes"
        r"|o'?clock))\b",
        text,
    )
    if match:
        hour = int(match.group(1))
        if 1 <= hour <= 12:
            # Vague for the same reason "छे बजे" is: "at 6" does not say
            # morning or evening, and a six o'clock school run is not the
            # same appointment as a six o'clock dinner.
            return time(hour, 0), _strip(text, match), True
        if 13 <= hour <= 23:
            # "at 18" can only be the 24-hour clock, so it is not vague.
            return time(hour, 0), _strip(text, match), False

    # "4 tomorrow", "tomorrow 4", "kal 5" - an hour with no preposition at
    # all, sitting next to a day word.
    #
    # This is not a phrasing people use so much as one the EXTRACTOR
    # produces: asked to copy the time expression verbatim, it returned
    # "4 tomorrow" for "meeting Rohan at 4 tomorrow", dropping the very
    # word the rule above depends on. The commitment then arrived with a
    # date and no time, so no alarm was offered.
    #
    # A day word next to the number is what makes this safe. "4 November"
    # is a date and must stay one; "4 tomorrow" cannot be anything but an
    # hour, because tomorrow is already the day.
    day_words = (
        r"tomorrow|today|tonight|yesterday|kal|aaj|parso|parson"
        r"|" + "|".join(WEEKDAYS)
    )
    match = re.search(
        rf"\b(\d{{1,2}})\s+(?:{day_words})\b"
        rf"|\b(?:{day_words})\s+(\d{{1,2}})(?!\s*(?:[:.]|\d|am|pm|st|nd|rd|th))\b",
        text,
    )
    if match:
        # Strip ONLY the number, never the day word beside it. Removing
        # the whole match took "tomorrow" out with the "4" and left
        # nothing for the date rules to read, so "4 tomorrow" resolved to
        # four o'clock on no particular day.
        index = 1 if match.group(1) else 2
        start, end = match.span(index)
        rest = re.sub(r"\s+", " ", text[:start] + " " + text[end:]).strip()

        hour = int(match.group(index))
        if 1 <= hour <= 12:
            return time(hour, 0), rest, True
        if 13 <= hour <= 23:
            return time(hour, 0), rest, False

    # "at 6 o'clock" - same thing, said longhand.
    match = re.search(r"\b(\d{1,2})\s*o'?clock\b", text)
    if match:
        hour = int(match.group(1))
        if 1 <= hour <= 12:
            return time(hour, 0), _strip(text, match), True

    match = re.search(
        r"\b(morning|afternoon|evening|tonight|night"
        # Hinglish, for the same reason as the day words below: real speech
        # mixes them into one sentence, and a vague Hindi time of day should
        # keep the date while refusing to pretend to a clock time.
        r"|subah|shaam|raat|dopahar)\b|सुबह|शाम|रात|दोपहर",
        text,
    )
    if match:
        # A time of day was mentioned but not a clock time.
        return None, text, True

    return None, text, False


def _strip(text: str, match: re.Match[str]) -> str:
    out = text[: match.start()] + " " + text[match.end() :]
    return re.sub(r"\s+", " ", out).replace(" at ", " ").strip()


def _next_weekday(anchor: date, target: int, *, strictly_after: bool) -> date:
    delta = (target - anchor.weekday()) % 7
    if delta == 0 and strictly_after:
        delta = 7
    return anchor + timedelta(days=delta)


def _month_day(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def resolve_due(raw: str | None, anchor: datetime) -> ResolvedDate:
    """Resolve `raw` against `anchor`, the session start in the user's own zone.

    `anchor` must be timezone-aware local time (see `time_utils.session_now`).
    """
    if raw is None or not raw.strip():
        return ResolvedDate(None, None, DateResolution.NONE)

    text = _clean(_from_hindi(_clean(raw)))
    if not text:
        return ResolvedDate(None, None, DateResolution.NONE)

    clock, text, vague_time = _extract_time(text)
    today = anchor.date()

    def done(value: date | None, resolution: DateResolution) -> ResolvedDate:
        # Anything vague about the time makes the whole answer ambiguous,
        # however certain the DATE is. There are two kinds of vague and
        # both matter:
        #
        #   "Friday morning"  - a time of day with no clock time at all
        #   "कल पांच बजे"      - a clock time with no morning or evening
        #
        # The second used to slip through, because this only looked at
        # `vague_time` when there was no clock. A real recording said
        # "کل پانچ بجے" - five o'clock tomorrow, meaning the evening - and
        # it came out as 05:00 marked CONFIDENT, which is a dawn alarm for
        # an evening interview and precisely the error the ambiguous
        # verdict exists to prevent.
        if vague_time:
            # Date and clock are both still returned: the app shows them
            # and asks, rather than hiding what it heard.
            return ResolvedDate(value, clock, DateResolution.AMBIGUOUS)
        return ResolvedDate(value, clock, resolution)

    # --- explicit ISO date -------------------------------------------------
    match = re.search(r"\b(\d{4})-(\d{2})-(\d{2})\b", text)
    if match:
        value = _month_day(
            int(match.group(1)), int(match.group(2)), int(match.group(3))
        )
        if value:
            return done(value, DateResolution.CONFIDENT)

    # --- "November 21" / "21 November" / "Nov 21st 2026" -------------------
    month_names = "|".join(MONTHS)
    match = re.search(
        rf"\b({month_names})\s+(\d{{1,2}})(?:st|nd|rd|th)?(?:,?\s+(\d{{4}}))?\b",
        text,
    )
    if not match:
        match = re.search(
            rf"\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?({month_names})"
            rf"(?:,?\s+(\d{{4}}))?\b",
            text,
        )
        if match:
            day, month_name, year = (
                match.group(1),
                match.group(2),
                match.group(3),
            )
        else:
            day = month_name = year = None
    else:
        month_name, day, year = match.group(1), match.group(2), match.group(3)

    if month_name and day:
        month = MONTHS[month_name]
        value = _month_day(int(year) if year else today.year, month, int(day))
        if value:
            # No year given and the date already passed: assume next year.
            if not year and value < today:
                value = _month_day(today.year + 1, month, int(day)) or value
            return done(value, DateResolution.CONFIDENT)

    # --- "5 tareekh", "15 तारीख": the next time that day of the month comes --
    match = re.search(r"(?<!\S)(\d{1,2})\s+(?:tareekh|tarikh|taarikh|तारीख|तारीख़)", text)
    if match:
        day = int(match.group(1))
        year, month = today.year, today.month
        if day < today.day:
            year, month = (year + 1, 1) if month == 12 else (year, month + 1)
        value = _month_day(year, month, day)
        return done(value, DateResolution.CONFIDENT if value else DateResolution.AMBIGUOUS)

    # --- day offsets -------------------------------------------------------
    #
    # Hinglish is handled alongside English rather than in a separate pass,
    # because real speech mixes them inside one sentence ("kal 6pm pe meeting
    # hai"). Transcription already copes - Whisper auto-detects and handles
    # Hindi - but a resolved date needs these words, and without them a
    # Hinglish deadline silently became `resolution: none`.
    #
    # ## "kal" means both tomorrow and yesterday
    #
    # Hindi disambiguates it by verb tense, which a regex cannot see. This
    # parser resolves DEADLINES, and a deadline is in the future, so "kal"
    # resolves forward. That is right for "kal tak bhej dunga" (I will send
    # it by tomorrow) and wrong for "kal bheja tha" (I sent it yesterday) -
    # and the second is a past statement that should not have produced a due
    # date at all, so the error is contained by the extractor rather than by
    # this table. The same reasoning applies to "parso", which is both the
    # day after tomorrow and the day before yesterday.
    #
    # The question-side parser in `core/when.py` faces backward and would
    # need the opposite choice. It does not implement these yet, and that
    # asymmetry is deliberate rather than forgotten.
    # The Urdu spellings have no \b around them on purpose: Arabic-script
    # words are not bounded by \b the way Latin ones are, so requiring it
    # would silently never match.
    if re.search(r"(?:\b(?:day after tomorrow|parso|parson)\b|پرسوں)", text):
        return done(today + timedelta(days=2), DateResolution.CONFIDENT)
    if re.search(r"(?:\b(?:tomorrow|kal)\b|کل)", text):
        return done(today + timedelta(days=1), DateResolution.CONFIDENT)
    if re.search(r"\byesterday\b", text):
        return done(today - timedelta(days=1), DateResolution.CONFIDENT)
    if re.search(
        r"(?:\b(?:today|tonight|this evening|this afternoon"
        r"|this morning|aaj|abhi)\b|آج|ابھی)",
        text,
    ):
        return done(today, DateResolution.CONFIDENT)

    # "in 3 days", "in two weeks", "3 days from now"
    match = re.search(
        r"\b(?:in|within|after)\s+(\d+|%s)\s+(day|week|month)s?\b"
        % "|".join(_NUMBER_WORDS),
        text,
    ) or re.search(
        r"\b(\d+|%s)\s+(day|week|month)s?\s+from now\b" % "|".join(_NUMBER_WORDS),
        text,
    )
    if match:
        token = match.group(1)
        count = int(token) if token.isdigit() else _NUMBER_WORDS[token]
        unit = match.group(2)
        if unit == "day":
            return done(today + timedelta(days=count), DateResolution.CONFIDENT)
        if unit == "week":
            # "in a week" is a point; "in two weeks" is still a point.
            return done(today + timedelta(weeks=count), DateResolution.CONFIDENT)
        # Months vary in length; treat as a range the user should confirm.
        return done(None, DateResolution.AMBIGUOUS)

    # --- vague windows -----------------------------------------------------
    # These imply a deadline exists without saying when. The brief is explicit
    # that these must surface as "needs date clarification".
    if re.search(
        r"\b(next week|next month|next year|this week|this month|"
        r"end of (?:the )?(?:week|month|quarter|year)|"
        r"later this week|sometime|soon|asap|in a bit|eventually|"
        r"the coming week|coming weeks|next few days|couple of days)\b",
        text,
    ):
        return done(None, DateResolution.AMBIGUOUS)

    # --- weekdays ----------------------------------------------------------
    weekday_names = "|".join(WEEKDAYS)
    match = re.search(rf"\b(next|this|coming)?\s*({weekday_names})\b", text)
    if match:
        qualifier = (match.group(1) or "").strip()
        target = WEEKDAYS[match.group(2)]
        if qualifier == "next":
            # "next Friday" means this coming Friday to some speakers and the
            # one after to others. Genuinely ambiguous: do not pick one.
            return done(
                _next_weekday(today, target, strictly_after=True),
                DateResolution.AMBIGUOUS,
            )
        if today.weekday() == target:
            # Said on a Friday, "by Friday" may mean today or a week out.
            return done(today, DateResolution.AMBIGUOUS)
        return done(
            _next_weekday(today, target, strictly_after=True),
            DateResolution.CONFIDENT,
        )

    # --- weekend -----------------------------------------------------------
    if re.search(r"\b(this )?weekend\b", text):
        return done(
            _next_weekday(today, 5, strictly_after=True), DateResolution.AMBIGUOUS
        )

    # A bare clock time with no date: probably today, but don't assume.
    if clock is not None:
        return ResolvedDate(None, clock, DateResolution.AMBIGUOUS)
    if vague_time:
        return ResolvedDate(None, None, DateResolution.AMBIGUOUS)

    return ResolvedDate(None, None, DateResolution.NONE)
