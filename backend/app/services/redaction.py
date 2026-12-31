"""Secrets said aloud, removed before anything is kept.

An always-on microphone hears one-time codes read out to a courier, a wifi
password said across the room, a card number spelt out to a call centre. A
memory product that stores those, indexes them, embeds them and sends them to
an LLM provider in every question's context has turned a convenience into a
liability, and nothing about that copy is useful later: a one-time code is
worthless within minutes and valuable to exactly one kind of person.

## Why not Omi's patterns

Omi keeps secrets out of memory with patterns written for typed text -
`otp is 482913`, `password: hunter2`. Speech does not arrive like that. The
memory bench's corpus (built to sound like this product's transcripts)
carries one of each, and those patterns catch neither:

    Meera: Can you read me the OTP for the courier portal?
    Kabir: It's four eight two nine one three.
    Pulkit:  The wifi password is lumen at twenty twenty six, I'll stick it...

The code is spelt out in words, and it is in the line *after* the cue. The
password is a phrase, ended by a comma, not a token after a colon. So this
module reads digit runs in words as well as figures, looks back across the
previous two spans for the cue, and takes a stated password to the end of its
clause.

## What is removed, and what is deliberately not

Removed: one-time codes and PINs (with a cue nearby), passwords (said as
"the password is..." or as the answer to "what's the password?"), card
numbers (Luhn-valid, no cue needed), Aadhaar numbers (Verhoeff-valid, or with
a cue), bank account numbers (with a cue), and typed credentials should they
ever arrive (API keys, private keys).

Kept: phone numbers, amounts, dates, addresses. They are personal, not
secret, and they are what a memory is for ("what was the courier's number?").

The text is replaced, not blanked - `[redacted: one-time code]` - so the
transcript still reads as what happened ("Kabir read out the OTP") and nobody
mistakes a gap for a transcription failure.

## Precision over recall, measured

A redactor that eats ordinary numbers destroys the record it protects. Every
rule that could fire on an ordinary number needs either a cue word or a
checksum: no bare "six digits" rule. See `tests/test_redaction.py` for the
negatives it must leave alone, and the commit for the false-positive count on
real and benchmark transcripts.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import TypeVar

from pydantic import BaseModel

ONE_TIME_CODE = "one-time code"
PASSWORD = "password"
CARD = "card number"
AADHAAR = "Aadhaar number"
ACCOUNT = "account number"
CREDENTIAL = "credential"


def placeholder(category: str) -> str:
    return f"[redacted: {category}]"


#: How many spans back a cue can sit: "can you read me the OTP?" ...
#: "sure, one sec" ... "it's 4829".
CUE_REACH = 2
#: How far, in characters, a cue in the same text may sit from the number.
#: Without it, "OTP" in the first line of a long summary would license every
#: number after it.
CUE_DISTANCE = 60

_DIGIT_WORDS = {
    "zero": "0", "oh": "0", "one": "1", "two": "2", "three": "3",
    "four": "4", "five": "5", "six": "6", "seven": "7", "eight": "8",
    "nine": "9",
}
_REPEAT_WORDS = {"double": 2, "triple": 3}

_OTP_CUE = re.compile(
    r"\b(?:otp|o\.t\.p\b|one[- ]time (?:password|pin|code)|"
    r"(?:verification|security|confirmation|login|auth(?:entication)?|access) code|"
    r"code (?:is|was)|pin (?:code|number|is|was)|passcode|cvv|cvc)\b",
    re.IGNORECASE,
)
_ACCOUNT_CUE = re.compile(r"\baccount (?:number|no\.?)\b", re.IGNORECASE)
_AADHAAR_CUE = re.compile(r"\baadha+r\b", re.IGNORECASE)

#: "the password is X", "wifi password: X", "pin was X". X runs to the end of
#: its clause, at most eight words: passwords are phrases now.
_PASSWORD_STATED = re.compile(
    r"\b(?:wi-?fi |wifi )?(?:password|passcode|passphrase|pass word)"
    r"(?: for [\w'-]+(?: [\w'-]+){0,3}?)?\s*(?:is|was|:|=|it's|its)\s+"
    r"([^.,;!?\n]+)",
    re.IGNORECASE,
)
#: What follows "the password is" when it is not a password: talk ABOUT the
#: password ("is wrong", "was changed", "is the same as..."). Checked against
#: the first word only.
_NOT_A_PASSWORD = frozenset(
    """wrong incorrect correct right changed reset expired same different
    case required needed too not still saved stored written sent shared weak
    strong hard easy long short fine ok okay updated there here missing
    invalid valid protected in on at with from under somewhere probably
    something what that which the a an my your his her our their also just
    really very going getting being been printed taped stuck locked""".split()
)
_PASSWORD_ASKED = re.compile(
    r"\b(?:password|passcode|passphrase|pin)\b[^?]*\?", re.IGNORECASE
)
#: A stated password is cut at this many words: passwords are phrases now,
#: but a run-on sentence after "the password is" is not all password.
_ANSWER_WORDS = 8
#: An answer to "what's the password?" counts only if it is this short...
_REPLY_WORDS = 6
#: ...and does not open like a non-answer ("no idea", "I'll check").
_NOT_A_REPLY = frozenset(
    """no nope not i i'll i'm i've don't dunno idea sorry ask wait hold let
    check hmm um uh what which why who where when the it same same, you
    we they he she maybe later one moment sec second""".split()
)

_CREDENTIALS = [
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)", re.DOTALL),
    re.compile(r"\b(?:sk|rk)[-_][A-Za-z0-9_-]{16,}\b"),
    re.compile(r"\bghp_[A-Za-z0-9_]{20,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"\bgsk_[A-Za-z0-9]{20,}\b"),
]

_TOKEN = re.compile(r"[A-Za-z]+|\d+|[^\sA-Za-z\d]")
_SEPARATORS = {",", "-", ".", "/"}


@dataclass(frozen=True)
class _Run:
    """A run of spoken or written digits: where it is and what it says."""

    start: int
    end: int
    digits: str


def digit_runs(text: str) -> list[_Run]:
    """Every run of digits, in figures or words, that could be one number.

    "four eight two nine one three", "4829 13", "double seven 3",
    "98, 76, 54" all read as one run. A word that is not a digit, or two
    separators in a row, ends the run.
    """
    runs: list[_Run] = []
    tokens = list(_TOKEN.finditer(text))
    i = 0
    while i < len(tokens):
        start = end = None
        digits = ""
        repeat = 1
        last_was_separator = False
        j = i
        while j < len(tokens):
            word = tokens[j].group()
            lower = word.lower()
            if word.isdigit():
                digits += word * repeat
                repeat, last_was_separator = 1, False
            elif lower in _DIGIT_WORDS and (lower != "oh" or digits):
                digits += _DIGIT_WORDS[lower] * repeat
                repeat, last_was_separator = 1, False
            elif lower in _REPEAT_WORDS and j + 1 < len(tokens) and (
                tokens[j + 1].group().lower() in _DIGIT_WORDS
                or tokens[j + 1].group().isdigit()
            ):
                repeat = _REPEAT_WORDS[lower]
            elif word in _SEPARATORS and digits and not last_was_separator:
                last_was_separator = True
                j += 1
                continue
            else:
                break
            if start is None:
                start = tokens[j].start()
            end = tokens[j].end()
            j += 1
        if digits and start is not None and end is not None:
            runs.append(_Run(start, end, digits))
            i = j
        else:
            i += 1
    return runs


def luhn_valid(digits: str) -> bool:
    total = 0
    for index, char in enumerate(reversed(digits)):
        value = int(char)
        if index % 2:
            value *= 2
            if value > 9:
                value -= 9
        total += value
    return total % 10 == 0


_VERHOEFF_D = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 2, 3, 4, 0, 6, 7, 8, 9, 5],
    [2, 3, 4, 0, 1, 7, 8, 9, 5, 6], [3, 4, 0, 1, 2, 8, 9, 5, 6, 7],
    [4, 0, 1, 2, 3, 9, 5, 6, 7, 8], [5, 9, 8, 7, 6, 0, 4, 3, 2, 1],
    [6, 5, 9, 8, 7, 1, 0, 4, 3, 2], [7, 6, 5, 9, 8, 2, 1, 0, 4, 3],
    [8, 7, 6, 5, 9, 3, 2, 1, 0, 4], [9, 8, 7, 6, 5, 4, 3, 2, 1, 0],
]
_VERHOEFF_P = [
    [0, 1, 2, 3, 4, 5, 6, 7, 8, 9], [1, 5, 7, 6, 2, 8, 3, 0, 9, 4],
    [5, 8, 0, 3, 7, 9, 6, 1, 4, 2], [8, 9, 1, 6, 0, 4, 3, 5, 2, 7],
    [9, 4, 5, 3, 1, 2, 6, 8, 7, 0], [4, 2, 8, 6, 5, 7, 3, 9, 0, 1],
    [2, 7, 9, 3, 8, 0, 6, 4, 1, 5], [7, 0, 4, 6, 9, 1, 3, 2, 5, 8],
]


def verhoeff_valid(digits: str) -> bool:
    check = 0
    for index, char in enumerate(reversed(digits)):
        check = _VERHOEFF_D[check][_VERHOEFF_P[index % 8][int(char)]]
    return check == 0


@dataclass
class Redaction:
    text: str
    found: Counter[str] = field(default_factory=Counter)

    @property
    def changed(self) -> bool:
        return bool(self.found)


def _replace(text: str, cuts: list[tuple[int, int, str]]) -> str:
    """Apply non-overlapping cuts, earliest first wins an overlap."""
    out, cursor = [], 0
    for start, end, category in sorted(cuts):
        if start < cursor:
            continue
        out.append(text[cursor:start])
        out.append(placeholder(category))
        cursor = end
    out.append(text[cursor:])
    return "".join(out)


def redact(text: str, *, context: Sequence[str] = ()) -> Redaction:
    """Redact one piece of speech. `context` is what was said just before,
    oldest first: it can supply a cue, and is never itself changed."""
    if not text:
        return Redaction(text)
    cuts: list[tuple[int, int, str]] = []

    for pattern in _CREDENTIALS:
        cuts += [(m.start(), m.end(), CREDENTIAL) for m in pattern.finditer(text)]

    for match in _PASSWORD_STATED.finditer(text):
        # The clause, at most eight words: passwords are phrases now, but a
        # run-on sentence after "the password is" is not all password.
        words = list(re.finditer(r"\S+", match.group(1)))[:_ANSWER_WORDS]
        if words and words[0].group().lower().strip("'\"") not in _NOT_A_PASSWORD:
            start = match.start(1)
            cuts.append((start + words[0].start(), start + words[-1].end(), PASSWORD))

    # The answer to "what's the password?" in the previous span or two.
    if context and any(_PASSWORD_ASKED.search(c) for c in context[-CUE_REACH:]):
        lead = re.match(
            r"\s*(?:(?:it's|its|it is|that's|yeah|yes|sure|ok|okay)[,.]?\s+)*",
            text,
            re.IGNORECASE,
        )
        begin = lead.end() if lead else 0
        reply = text[begin:].rstrip(" .!")
        words = reply.split()
        if (
            0 < len(words) <= _REPLY_WORDS
            and words[0].lower().strip(",.") not in _NOT_A_REPLY
            and not reply.endswith("?")
        ):
            cuts.append((begin, begin + len(reply), PASSWORD))

    def cued(pattern: re.Pattern[str], run: _Run) -> bool:
        """A cue near the number, or just before this text began."""
        if run.start <= CUE_DISTANCE and any(
            pattern.search(c) for c in context[-CUE_REACH:]
        ):
            return True
        return any(
            m.start() - CUE_DISTANCE <= run.start and m.end() + CUE_DISTANCE >= run.end
            for m in pattern.finditer(text)
        )

    for run in digit_runs(text):
        otp_cue = cued(_OTP_CUE, run)
        account_cue = cued(_ACCOUNT_CUE, run)
        aadhaar_cue = cued(_AADHAAR_CUE, run)
        n = len(run.digits)
        if 13 <= n <= 19 and luhn_valid(run.digits):
            cuts.append((run.start, run.end, CARD))
        elif n == 12 and (
            aadhaar_cue or (run.digits[0] in "23456789" and verhoeff_valid(run.digits))
        ):
            cuts.append((run.start, run.end, AADHAAR))
        elif account_cue and 9 <= n <= 18:
            cuts.append((run.start, run.end, ACCOUNT))
        elif otp_cue and 4 <= n <= 8:
            cuts.append((run.start, run.end, ONE_TIME_CODE))

    if not cuts:
        return Redaction(text)
    kept = []
    cursor = -1
    for cut in sorted(cuts):
        if cut[0] >= cursor:
            kept.append(cut)
            cursor = cut[1]
    return Redaction(_replace(text, kept), Counter(c[2] for c in kept))


SpanT = TypeVar("SpanT", bound=BaseModel)


def redact_spans(
    spans: Sequence[SpanT], *, context: Sequence[str] = ()
) -> tuple[list[SpanT], Counter[str]]:
    """Redact consecutive spans, each read with the ones before it.

    `context` is the tail of the previous segment, so a cue at the end of one
    upload still reaches an answer at the start of the next.
    """
    history = list(context)
    out: list[SpanT] = []
    found: Counter[str] = Counter()
    for span in spans:
        text = getattr(span, "text", "")
        result = redact(text, context=history)
        history.append(text)  # the cue is in what was said, not the redaction
        if result.changed:
            found += result.found
            span = span.model_copy(update={"text": result.text})
        out.append(span)
    return out, found
