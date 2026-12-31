"""Is somebody asking about their own time?

"Am I free Thursday at 4?" is not a question about what was said, and a search
of past conversations answers it badly. The answer is in their calendar and
tasks, and the calendar never leaves the phone. So the server does one half:
it recognises the question and works out which day and hour it is about. The
phone does the other (`mobile/src/plan/say.ts`).

Rules and no model: it costs no AI request, and an ordinary question must
never be taken for one of these on a model's mood. Whenever the day cannot be
worked out from words that seem to give one, it says so by returning None and
the question is answered the ordinary way.
"""

from __future__ import annotations

import datetime as dt
import re

from app.core.dates import part_of_day, resolve_due
from app.core.time_utils import utc_now, zone_of
from app.models.plan import PlanQuestion
from app.services.query import Language, language_of

WEEK = 7

_TIME = r"(\d{1,2})(?:[:.](\d{2}))?\s*([ap])?\.?(?:(?<=[ap])m|(?<=[ap]\.)\s*m)?\.?"

#: Asks it outright. No day given means today.
_ASKS = re.compile(
    r"\b(?:am|are|will|would|can)\s+(?:i|we)\s+(?:be\s+|still\s+|already\s+)*"
    r"(?:free|busy|available|booked)\b(?!\s+(?:of|to\s+(?!meet|talk|call|join|catch|come|go)))"
    r"|\bif\s+(?:i|we)(?:'m|\s+am|\s+are)\s+(?:free|busy|available)\b(?!\s+(?:of|to)\b)"
    r"|\bwhat(?:'s|\s+is|\s+does)\s+(?:on\s+)?my\s+(?:schedule|calendar|day)\b"
    r"|\bwhen\s+do\s+i\s+have\s+(?:some\s+|any\s+)?(?:free\s+)?time\b",
    re.IGNORECASE,
)
_WHEN = re.compile(r"\bwhen\b|\bkab\b|(?<!\S)कब(?!\S)", re.IGNORECASE)
#: Only about time when a day or an hour comes with it: "do I have anything on
#: the budget?" is not.
_MAYBE = re.compile(
    r"\b(?:do|have)\s+(?:i|we)\s+(?:have\s+|got\s+)?"
    r"(?:(?:any|some)\s*thing\b(?!\s+(?:to|pending|due|for|about|with|from|left))"
    r"|(?:any\s+|a\s+|some\s+)?(?:free\s+)?(?:time|slot|gap)\b)",
    re.IGNORECASE,
)

#: Hindi: free or busy, and a first-person verb, which is what makes it "am I".
_HINDI_FREE = re.compile(
    r"(?<!\S)(?:free|khali|khaali|busy|available|फ्री|फ़्री|खाली|ख़ाली|बिजी|बिज़ी|व्यस्त)(?!\S)", re.IGNORECASE
)
_HINDI_ME = re.compile(
    r"(?<!\S)(?:hu|hun|hoon|hoonga|hunga|hungi|hoongi|rahunga|rahungi|rahoonga|rahoongi"
    r"|हूँ|हूं|हूंगा|हूँगा|हूंगी|हूँगी|रहूँगा|रहूंगा|रहूँगी|रहूंगी)(?![^\s?.!,।])",
    re.IGNORECASE,
)
_HINDI_TIME = re.compile(
    r"(?<!\S)(?:mere\s+paas|मेरे\s+पास)(?!\S).*(?<!\S)(?:time|waqt|samay|टाइम|समय|वक्त|वक़्त)(?!\S)",
    re.IGNORECASE,
)

#: "What did I say about being free on Thursday?" is about a conversation.
_ABOUT_TALK = re.compile(
    r"\b(?:did|was|were|had|said|told|asked|tha|thi|bola|kaha|bataya)\b"
    r"|(?<!\S)(?:था|थी|कहा|बोला|बताया)(?!\S)",
    re.IGNORECASE,
)

#: (from, for how many minutes) when a part of the day is all that was said.
_PARTS = {
    "morning": (8, 240), "afternoon": (12, 300), "evening": (17, 240),
    "tonight": (19, 180), "night": (19, 180),
    "subah": (8, 240), "सुबह": (8, 240), "dopahar": (12, 300), "दोपहर": (12, 300),
    "shaam": (17, 240), "शाम": (17, 240), "raat": (19, 180), "रात": (19, 180),
}
_NUMBERS = {"a": 1, "an": 1, "one": 1, "two": 2, "three": 3, "four": 4, "ek": 1, "do": 2, "teen": 3}

_FOR = re.compile(
    r"\bfor\s+(?:(half)\s+an?\s+hour|(\d+|an?|one|two|three|four)\s*(hours?|hrs?|minutes?|mins?)"
    r"(\s+and\s+a\s+half)?)\b",
    re.IGNORECASE,
)
_RANGE = re.compile(
    rf"(?<![\w:.]){_TIME}\s*(?:to|till|until|and|se|से|-|–)\s*{_TIME}(?:\s*(?:baje|बजे))?(?![\w:])",
    re.IGNORECASE,
)
_THIS_WEEK = re.compile(
    r"\bthis\s+week\b(?!\s*end)|\b(?:is|iss)\s+haft[ea]\b|इस\s+(?:हफ्ते|हफ़्ते|सप्ताह)", re.IGNORECASE
)
_NEXT_WEEK = re.compile(
    r"\bnext\s+week\b(?!\s*end)|\bagl[ei]\s+haft[ea]\b|अगले\s+(?:हफ्ते|हफ़्ते|सप्ताह)", re.IGNORECASE
)
_WEEKEND = re.compile(r"\b(next\s+)?week\s*end\b|वीकेंड", re.IGNORECASE)
#: What is left when nothing about the day was missed.
_CARRIES_NOTHING = frozenset(
    "am i we are is be will would can free busy available booked if when what what's do have has any "
    "anything something some time slot gap planned scheduled on at in the a an my schedule calendar "
    "day so and or then now right just hey audaxity tell me please check whether know look like does "
    "still already to for meet talk call join catch come go someone somebody next coming up "
    "kya main mai mein kab hu hun hoon hoonga hunga hungi hoongi rahunga rahungi khali khaali mere "
    "paas waqt samay koi kuch batao bataiye abhi toh ya hai "
    "क्या मैं कब हूँ हूं फ्री खाली मेरे पास समय टाइम कोई कुछ बताओ अभी तो या है".split()
)
_WORDS = re.compile(r"[\w'\u0900-\u097F]+")


def _likely_half(hour: int) -> int:
    """People make plans from eight till half past seven. "At 4" is the
    afternoon; the answer says the hour in full, so a wrong guess shows."""
    return hour + 12 if 1 <= hour <= 7 else hour


def _clock(hour: str, minute: str | None, half: str | None) -> int | None:
    """Minutes past midnight."""
    h, m = int(hour), int(minute or 0)
    if h > 23 or m > 59 or (half and not 1 <= h <= 12):
        return None
    if half:
        h = h % 12 + (12 if half.lower() == "p" else 0)
    return h * 60 + m


def _range(text: str) -> tuple[int, int, str] | None:
    """(start, minutes, the text without it) for "2 to 4", "11 se 1 baje"."""
    match = _RANGE.search(text)
    if not match:
        return None
    a_hour, a_min, a_half, b_hour, b_min, b_half = match.groups()
    start, end = _clock(a_hour, a_min, a_half), _clock(b_hour, b_min, b_half)
    if start is None or end is None:
        return None
    named = part_of_day(text) or next(
        (p for p in ("morning", "afternoon", "evening", "night") if re.search(rf"\b{p}\b", text)), None
    )
    if not a_half and int(a_hour) <= 12:
        if b_half:
            # "2 to 4 pm", "10 to 2 pm".
            same = _clock(a_hour, a_min, b_half)
            start = same if same is not None and same < end else start
        elif named:
            evening = _PARTS[named][0] >= 12 and int(a_hour) != 12
            start = start % 720 + (720 if evening else 0)
        else:
            start = _likely_half(int(a_hour)) * 60 + int(a_min or 0)
    if not b_half:
        while end <= start:
            end += 720
    if not 0 < end - start <= 14 * 60 or end > 1440:
        return None
    return start, end - start, f"{text[: match.start()]} {text[match.end() :]}"


def _length(text: str) -> tuple[int | None, str]:
    match = _FOR.search(text)
    if not match:
        return None, text
    half, number, unit, more = match.groups()
    if half:
        minutes = 30
    else:
        count = int(number) if number.isdigit() else _NUMBERS[number.lower()]
        minutes = count * 60 if unit.lower().startswith("h") else count
        minutes += 30 if more else 0
    if not 5 <= minutes <= 1440:
        return None, text
    return minutes, f"{text[: match.start()]} {text[match.end() :]}"


def read(question: str, *, tz: str = "UTC", now: dt.datetime | None = None) -> PlanQuestion | None:
    text = re.sub(r"\s+", " ", question.replace("’", "'")).strip()
    if not text or len(text) > 200 or _ABOUT_TALK.search(text):
        return None
    hindi = bool((_HINDI_FREE.search(text) and _HINDI_ME.search(text)) or _HINDI_TIME.search(text))
    outright = hindi or bool(_ASKS.search(text))
    if not outright and not _MAYBE.search(text):
        return None

    local = (now or utc_now()).astimezone(zone_of(tz))
    today = local.date()
    lowered = text.lower()
    minutes, rest = _length(lowered)
    start: int | None = None
    if window := _range(rest):
        start, minutes, rest = window

    days = 1
    day: dt.date | None = None
    if _WEEKEND.search(rest):
        day = today + dt.timedelta(days=(5 - today.weekday()) % 7)
        days = 2
        if today.weekday() == 6:
            day, days = (today, 1)
        if _WEEKEND.search(rest).group(1):  # type: ignore[union-attr]
            day, days = today + dt.timedelta(days=(5 - today.weekday()) % 7 + (7 if today.weekday() < 5 else 0)), 2
            if today.weekday() == 6:
                day = today + dt.timedelta(days=6)
        rest = _WEEKEND.sub(" ", rest)
    elif _NEXT_WEEK.search(rest):
        day, days = today + dt.timedelta(days=7 - today.weekday()), WEEK
        rest = _NEXT_WEEK.sub(" ", rest)
    elif _THIS_WEEK.search(rest):
        day, days = today, WEEK - today.weekday()
        rest = _THIS_WEEK.sub(" ", rest)

    found = resolve_due(rest, local)
    if day is None:
        day = found.date
    if start is None and found.time is not None:
        hour = found.time.hour
        said = re.search(r"\d\s*[ap]\.?\s*m\b|\d\s*:\s*\d\d|\bmorning\b|\bnight\b", rest) or part_of_day(rest)
        start = (hour if said else _likely_half(hour)) * 60 + found.time.minute
    if start is None:
        part = next(
            (p for p in _PARTS if re.search(rf"(?<!\S){p}(?![^\s?.!,।])", rest)), None
        )
        if part is not None:
            hour, long = _PARTS[part]
            start, minutes = hour * 60, minutes or long

    if day is None:
        if not outright and start is None:
            return None
        # A day was named in words nobody here knows ("on my birthday"):
        # answering about today instead would be a confident wrong answer.
        left = [
            w for w in _WORDS.findall(rest)
            if w not in _CARRIES_NOTHING and w not in _PARTS and not re.fullmatch(r"\d+(?:[ap]m)?", w)
            and w not in ("baje", "बजे", "o'clock", "pm", "am", "noon", "midnight", "around", "about", "by", "ko", "को")
        ]
        if left:
            return None
        day = today
        if _WHEN.search(rest) and start is None:
            days = WEEK
    if day < today:
        return None
    spoken = language_of(question)
    return PlanQuestion(
        date=day,
        days=days,
        time=f"{start // 60 % 24:02d}:{start % 60:02d}" if start is not None else None,
        minutes=minutes,
        # "Kal main free hoon?" is too few words for `language_of` to be sure of,
        # but a Hindi verb is what made it this question.
        language="hinglish" if hindi and spoken is Language.ENGLISH else spoken.value,
    )
