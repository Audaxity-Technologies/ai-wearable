"""Did they say yes, and was it read to them first?

The voice model decides what to say. It does not decide what was agreed: it is
eager to please, it mishears, and it can be talked round. These are plain
functions over the transcript, and they are strict in one direction only.
Anything not plainly a yes is not a yes, and the cost of that is being asked
once more.
"""

from __future__ import annotations

import datetime as dt
import re
import unicodedata
from difflib import SequenceMatcher
from enum import StrEnum

from app.services.hindi import romanise, to_english


class Said(StrEnum):
    YES = "yes"
    NO = "no"
    DROP = "drop"
    UNCLEAR = "unclear"


#: One of these has to be there. "Acha", "hmm" and "right" on their own are
#: what people say while listening, so they are not here.
_YES = {
    "yes", "yeah", "yep", "yup", "yess", "sure", "ok", "okay", "approve", "approved",
    "confirm", "confirmed", "correct", "absolutely", "definitely", "haan", "haa", "han",
    "bilkul", "theek", "thik", "pakka",
}
_YES_PHRASES = (
    "go ahead", "do it", "do that", "set it", "add it", "set that", "sounds good", "looks good",
    "thats right", "please do", "kar do", "kardo", "lagado", "kar dijiye", "kar dijie", "kar de", "kar dena",
    "laga do", "laga dijiye", "laga de", "daal do", "sahi hai", "ji haan", "set kar", "of course",
)
#: May stand beside a yes without changing it.
_FILLER = {
    "please", "it", "that", "this", "them", "those", "these", "both", "all",
    "the", "for", "me", "my", "thanks", "thank", "you", "and", "just", "so", "um", "uh", "oh",
    "well", "thats", "is", "right", "good", "fine", "perfect", "great", "done", "go", "ahead",
    "do", "set", "add", "mark", "as", "audaxity", "of", "course", "sounds", "looks", "ji",
    "hai", "kar", "kardo", "lagado", "dijiye", "dijie", "de", "dena", "do", "laga", "daal", "sahi",
    "sab", "sabhi", "dono", "ise", "isko", "yeh", "ye", "usko", "bhai", "acha",
    "achha", "accha", "to", "na", "hi", "bas", "chalo", "remind", "reminder", "alarm", "now",
    "will", "work", "works", "i", "agree", "a", "can", "want", "would", "like", "put", "exactly",
    "yours", "mine", "its",
}
_NO = {
    "no", "nope", "nah", "not", "dont", "never", "stop", "wait", "hold", "but", "except",
    "instead", "actually", "later", "cancel", "change", "maybe", "unless", "if", "wrong",
    "nahi", "nahin", "nai", "mat", "ruko", "ruk", "rukiye", "lekin", "magar", "par", "baad",
    "galat", "abhi", "shayad", "agar", "badal", "badlo", "only",
}
#: "No" can mean "not now". Dropping something for good takes saying so.
_DROP_PHRASES = (
    "remove it", "remove that", "remove this", "delete it", "delete that", "drop it", "drop that",
    "reject it", "reject that", "reject", "get rid of", "dont need it", "dont need that",
    "dont need this", "do not need", "dont want it", "dont want this", "cancel it", "cancel that",
    "hata do", "hatado", "hatao", "hata dijiye", "hata de", "nahi chahiye", "nahin chahiye", "zaroorat nahi",
    "zarurat nahi", "remove", "delete", "remove them", "delete them",
)

_NUKTA = "\u093c"


def words(text: str) -> list[str]:
    """Lower-case words, with Devanagari in the letters people type it in."""
    text = re.sub(r"<[^>]*>", " ", text)  # "<noise>"
    text = unicodedata.normalize("NFD", text).replace(_NUKTA, "")
    text = unicodedata.normalize("NFC", text).lower().replace("'", "").replace("\u2019", "")
    out = []
    for word in re.findall(r"[\u0900-\u097f]+|[^\W_]+", text):
        word = _DEVANAGARI.get(word) or (romanise(word) if word[0] >= "\u0900" else word)
        out.extend(word.split())
    return out


#: The few that decide it, spelt out rather than left to a transliterator.
_DEVANAGARI = {
    "हाँ": "haan", "हां": "haan", "हा": "haan", "जी": "ji", "ठीक": "theek", "है": "hai",
    "कर": "kar", "करो": "kar do", "दो": "do", "दीजिए": "dijiye", "दीजिये": "dijiye", "दे": "de",
    "देना": "dena", "लगा": "laga", "डाल": "daal", "सही": "sahi", "बिल्कुल": "bilkul",
    "बिलकुल": "bilkul", "सब": "sab", "सभी": "sabhi", "दोनों": "dono", "तीनों": "teeno",
    "इसे": "ise", "इसको": "isko", "यह": "yeh", "ये": "ye", "नहीं": "nahi", "नही": "nahi",
    "ना": "nahi", "न": "nahi", "मत": "mat", "रुको": "ruko", "रुकिए": "rukiye", "लेकिन": "lekin",
    "मगर": "magar", "पर": "par", "बाद": "baad", "में": "mein", "गलत": "galat", "अभी": "abhi",
    "शायद": "shayad", "अगर": "agar", "हटा": "hata", "हटाओ": "hatao", "चाहिए": "chahiye",
    "अच्छा": "acha", "प्लीज": "please", "ओके": "okay", "ओक": "okay", "यस": "yes", "नो": "no",
    "सेट": "set", "डिलीट": "delete", "रिमूव": "remove", "इट": "it", "कैंसिल": "cancel", "कॉल": "call", "मीटिंग": "meeting",
}


def what_they_said(text: str, read_back: str = "") -> Said:
    """What an answer to a read-back amounts to.

    YES needs a yes word and nothing else but filler or words from the
    read-back itself ("yes, call the dentist"). One unexpected word could be
    the correction ("yes, at six"), so it makes the whole thing unclear.
    """
    said = words(text)
    if not said:
        return Said.UNCLEAR
    # "Set that one" is not one o'clock.
    said = re.sub(r"\b(this|that) one\b", r"\1", " ".join(said)).split()
    line = f" {' '.join(said)} "
    if any(f" {phrase} " in line for phrase in _DROP_PHRASES):
        # "Don't remove it" is the opposite of what it contains.
        kept = re.search(r" (dont|not|never|mat) (remove|delete|drop|reject|cancel) ", line)
        hedged = _NO & set(said) & {"wait", "but", "actually", "maybe", "if", "lekin", "ruko"}
        return Said.UNCLEAR if kept or hedged or "?" in text else Said.DROP
    if _NO & set(said):
        return Said.NO if {"no", "nope", "nah", "nahi", "nahin"} & set(said) else Said.UNCLEAR
    if "?" in text:
        return Said.UNCLEAR
    plain = bool(_YES & set(said))
    # "I can do it" is about them, not an order to us.
    asked = "i" not in said and any(f" {phrase} " in line for phrase in _YES_PHRASES)
    if not (plain or asked):
        return Said.UNCLEAR
    # Numbers are never waved through: "yes, at two" may be a new time.
    known = (_YES | _FILLER | set(words(read_back))) - _NUMBERS
    fits = all(word in known and not word[0].isdigit() for word in said)
    return Said.YES if fits else Said.UNCLEAR


# --- was it read out? ----------------------------------------------------------

_HOURS = {
    1: ("one", "ek"), 2: ("two", "do"), 3: ("three", "teen"), 4: ("four", "char", "chaar"),
    5: ("five", "paanch", "panch"), 6: ("six", "chhe", "che", "chhah", "chah"),
    7: ("seven", "saat", "sat"), 8: ("eight", "aath", "ath"), 9: ("nine", "nau"),
    10: ("ten", "das"), 11: ("eleven", "gyarah"), 12: ("twelve", "barah", "noon", "midnight"),
}
#: "Do" is two in Hindi and a verb in both languages, so it is let through:
#: "do baje" still fails on "baje".
_NUMBERS = {name for names in _HOURS.values() for name in names} - {"do"}
_DAYS = (
    ("monday", "somvar", "somwar"), ("tuesday", "mangalvar", "mangalwar"),
    ("wednesday", "budhvar", "budhwar"), ("thursday", "guruvar", "guruwar"),
    ("friday", "shukravar", "shukrawar"), ("saturday", "shanivar", "shaniwar"),
    ("sunday", "ravivar", "raviwar", "itvar"),
)
_SMALL = {"the", "a", "an", "to", "of", "for", "and", "in", "on", "at", "with", "my", "your"}


def _heard(word: str, spoken: list[str]) -> bool:
    return any(
        word == other or (len(word) > 3 and SequenceMatcher(None, word, other).ratio() >= 0.75)
        for other in spoken
    )


def was_read_out(
    spoken: str,
    *,
    title: str,
    date: dt.date | None = None,
    time: dt.time | None = None,
    today: dt.date | None = None,
) -> bool:
    """Whether what Audaxity said out loud had the title, day and hour in it.

    What it was told to say and what it said are two things. This compares
    the second with the action itself.
    """
    heard = words(spoken) + words(to_english(spoken))
    parts = [w for w in words(title) if w not in _SMALL] or words(title)
    if not parts or sum(_heard(w, heard) for w in parts) < 0.6 * len(parts):
        return False
    if date is not None:
        names = {str(date.day), f"{date.day}st", f"{date.day}nd", f"{date.day}rd", f"{date.day}th"}
        names.update(_DAYS[date.weekday()])
        if today is not None and date == today:
            names.update(("today", "aaj", "tonight"))
        elif today is not None and date == today + dt.timedelta(days=1):
            names.update(("tomorrow", "kal"))
        if not names & set(heard):
            return False
    if time is not None:
        hour = time.hour % 12 or 12
        after = hour % 12 + 1
        names = {str(hour), str(time.hour), f"{time.hour:02d}", *_HOURS[hour]}
        names.update(f"{hour}{half}" for half in ("am", "pm"))
        if time.minute:
            names.update((str(after), *_HOURS[after]))  # "quarter to six"
        if not names & set(heard):
            return False
    return True
