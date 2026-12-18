"""Reading a question before searching for it.

The search half of this app speaks English: the embedding model is English
only, and the keyword half matches words. Its user does not. Measured on the
memory bench (`evals/memory_bench/hindi.py`), the same 44 questions found the
right conversation 92% of the time in English, 66% in Hinglish and 11% in
Hindi.

So a question is read first: what it means in English, another way it could
have been said, the Hindi words a transcript might hold, and the dates it is
about. "Kal" is yesterday or tomorrow depending on the verb, which a word
list cannot tell and a model can.

Reading widens the search and nothing else. It is never shown as what the
user said, never cited. When no model answers, a word list does (`services/hindi.py`).
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import re
from collections import OrderedDict
from enum import StrEnum

from pydantic import BaseModel, Field, field_validator

from app.core.logging import get_logger, log_event
from app.core.text import extract_json_object
from app.core.time_utils import utc_now, zone_of
from app.core.when import resolve_when
from app.services.hindi import to_english
from app.services.llm.base import LLMDriver

logger = get_logger(__name__)

CACHE = 256
#: Somebody is waiting. Past this the question is searched as typed.
TIMEOUT_S = 8.0


class Language(StrEnum):
    ENGLISH = "english"
    HINGLISH = "hinglish"
    HINDI = "hindi"


#: How the answer should be written, appended to the answering prompt.
REPLY_IN = {
    Language.ENGLISH: "",
    Language.HINGLISH: (
        "\nThe question is in Hinglish. Write the answer in natural Hinglish: "
        "Hindi in Roman letters, keeping the English words people really use. "
        "Never Devanagari. Keep quotes exactly as the source has them.\n"
    ),
    Language.HINDI: (
        "\nThe question is in Hindi. Write the answer in simple spoken Hindi, "
        "in Devanagari. Keep names and quotes exactly as the source has them.\n"
    ),
}

_DEVANAGARI = re.compile(r"[ऀ-ॿ]")
#: Roman Hindi that is not also an English word. Two are needed, or one of
#: the few that settle it alone.
_SURE = frozenset(
    "kya kyun kyu kaun kahan kaise kaisa kaisi kitna kitne kitni kab hai hain "
    "tha thi humne maine mujhe mera meri mere hamara hamari unka uska kisne "
    "kaunsi kaunsa batao bataiye karna chahiye nahi nahin".split()
)
_LIKELY = frozenset(
    "ka ki ke ko se mein aur toh bhi pe wala wali wale raha rahi gaya gayi ne "
    "kal aaj parso abhi pehle baad baare saath jo jis kis kuch sab bola bataya "
    "du lu dena lena karu".split()
)
#: Question and time words. Searching for them finds every conversation.
_FILLER = frozenset(
    "kab kya kaun kahan kitna kitne kitni kaise kyun kal aaj parso mujhe mera "
    "meri humne maine karna kiya batao कब क्या कौन कहाँ कहां कितना कितने कितनी "
    "कैसे क्यों कल आज परसों मुझे मेरा मेरी हमने मैंने करना किया बताओ है था".split()
)
#: "Yesterday" is about the past; "due Friday" is not, and the rule-based
#: reader of dates only looks backwards.
_PAST = re.compile(
    r"\b(did|was|were|had|said|told|talked|discussed|happened|promised|decided|agreed|met|yesterday|ago)\b",
    re.IGNORECASE,
)
_AHEAD = re.compile(r"\b(day after )?tomorrow\b", re.IGNORECASE)
_LATIN = re.compile(r"[a-z]+")


def language_of(text: str) -> Language:
    if _DEVANAGARI.search(text):
        return Language.HINDI
    words = _LATIN.findall(text.lower())
    if any(w in _SURE for w in words) or sum(w in _LIKELY for w in words) >= 2:
        return Language.HINGLISH
    return Language.ENGLISH


class QueryReading(BaseModel):
    original: str
    language: Language = Language.ENGLISH
    english: str = ""
    rephrased: str = ""
    #: Hindi words for the things asked about, in both scripts.
    words: list[str] = Field(default_factory=list)
    #: When the conversation happened, if the question says.
    said_from: dt.date | None = None
    said_to: dt.date | None = None
    #: When the thing is due or planned, if the question says.
    due_from: dt.date | None = None
    due_to: dt.date | None = None
    failed: bool = False

    @field_validator("said_from", "said_to", "due_from", "due_to", mode="before")
    @classmethod
    def _date(cls, value: object) -> object:
        """A malformed date is no date; it must not cost the translation."""
        try:
            return dt.date.fromisoformat(str(value)[:10])
        except ValueError:
            return None

    @field_validator("english", "rephrased", mode="before")
    @classmethod
    def _text(cls, value: object) -> str:
        return str(value or "").strip()[:400]

    @field_validator("words", mode="before")
    @classmethod
    def _words(cls, value: object) -> list[str]:
        rows = value if isinstance(value, list) else []
        # Models write pairs as "काम/kaam" however they are asked not to.
        parts = [p.strip()[:40] for w in rows for p in str(w).split("/")]
        return [p for p in parts if p and p.lower() not in _FILLER][:10]

    @property
    def searches(self) -> list[str]:
        """What to search on meaning. The original only when it is English:
        the embedding model places Hindi text more or less at random."""
        own = self.original if self.language is Language.ENGLISH else ""
        texts = [t for t in (own, self.english, self.rephrased) if t]
        return list(dict.fromkeys(texts)) or [self.original]

    @property
    def said(self) -> tuple[dt.date, dt.date] | None:
        return _span(self.said_from, self.said_to)

    @property
    def due(self) -> tuple[dt.date, dt.date] | None:
        return _span(self.due_from, self.due_to)


def _span(a: dt.date | None, b: dt.date | None) -> tuple[dt.date, dt.date] | None:
    if a is None and b is None:
        return None
    start, end = a or b, b or a
    assert start is not None and end is not None
    return (start, end) if start <= end else (end, start)


SYSTEM = """\
You prepare a question for a search over the user's own recorded
conversations. You never answer it. Questions may be in English, Hindi, or
Hinglish (Hindi in Roman letters).

Return ONLY a JSON object:
{
  "english": "the question in plain English, same meaning, names unchanged",
  "rephrased": "the same thing as a short statement somebody might have said in the conversation, using different everyday words",
  "words": ["up to 6 Hindi words for the key things asked about, in Devanagari and in Roman letters; no names, no question words"],
  "said_from": "YYYY-MM-DD or null", "said_to": "YYYY-MM-DD or null",
  "due_from": "YYYY-MM-DD or null", "due_to": "YYYY-MM-DD or null"
}

- Write names in Roman letters in "english" and "rephrased".
- said_*: only when the question says WHEN THE TALK HAPPENED ("what did I
  promise yesterday", "pichhle hafte kya baat hui").
- due_*: only when it asks what is planned or due in a period ("what do I
  have tomorrow", "kal kya karna hai").
- "kal" is yesterday with a past verb and tomorrow with a future one. "parso"
  is two days away, the same way.
- A month or event that is merely the subject is not a date: "Diwali gifts"
  has none. "When is ...?" has none.
- Do not add facts, names or numbers that are not in the question.
"""


def _dates_by_rule(reading: QueryReading, now: dt.datetime) -> None:
    text = reading.english or reading.original
    ahead = _AHEAD.search(text)
    if ahead:
        days = {"tomorrow": 1, "day after tomorrow": 2}[ahead.group(0).lower()]
        reading.due_from = reading.due_to = now.date() + dt.timedelta(days=days)
        return
    if not _PAST.search(text):
        return
    window = resolve_when(text, now=now).resolved
    if window is not None:
        reading.said_from = window.start.date()
        reading.said_to = (window.end - dt.timedelta(seconds=1)).date()


class QueryReader:
    def __init__(self, *, llm: LLMDriver | None) -> None:
        self._llm = llm
        self._cache: OrderedDict[tuple[str, str], QueryReading] = OrderedDict()

    async def read(
        self, question: str, *, tz: str = "UTC", now: dt.datetime | None = None
    ) -> QueryReading:
        question = question.strip()
        language = language_of(question)
        today = (now or utc_now()).astimezone(zone_of(tz))
        key = (question.lower(), today.date().isoformat())
        if key in self._cache:
            self._cache.move_to_end(key)
            return self._cache[key]

        plain = QueryReading(original=question, language=language, failed=True)
        if language is not Language.ENGLISH:
            plain.english = to_english(question)
        _dates_by_rule(plain, today)
        # English needs no translating, and the free tiers allow about a
        # hundred requests a day: spending one per question on reading would
        # halve how many can be answered.
        if self._llm is None or language is Language.ENGLISH or not question:
            return plain
        try:
            response = await asyncio.wait_for(
                self._llm.complete_json(
                    system=SYSTEM,
                    user=(
                        f"Today is {today:%Y-%m-%d} ({today:%A}).\n\n"
                        f"QUESTION\n{question}\n"
                    ),
                ),
                TIMEOUT_S,
            )
            raw = json.loads(extract_json_object(response.text))
            if not isinstance(raw, dict) or not raw.get("english"):
                return plain
            reading = QueryReading.model_validate(
                {
                    **{k: raw.get(k) for k in (
                        "english", "rephrased", "words",
                        "said_from", "said_to", "due_from", "due_to",
                    )},
                    "original": question,
                    "language": language,
                }
            )
        except Exception as error:  # noqa: BLE001 - search it as typed
            log_event(logger, "query.unread", error=repr(error)[:200])
            return plain
        if reading.said is None and reading.due is None:
            _dates_by_rule(reading, today)
        self._cache[key] = reading
        if len(self._cache) > CACHE:
            self._cache.popitem(last=False)
        return reading
