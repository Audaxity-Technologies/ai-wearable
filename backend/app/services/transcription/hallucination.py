"""Discarding what Whisper invents when it is given silence.

Given near-silent audio, Whisper does not return an empty string. It
returns fluent, confident filler drawn from the captions it was trained on:
sign-offs, subscribe prompts, and occasionally a stray sentence in another
language entirely.

The first morning of real wear produced eight segments. Six were silence,
and they came back as:

    ". Thank you."
    ". Thank you."
    ". Oh, I'm going to interview you tomorrow."
    "Que ela quer olhar E aí"
    "I'm going to go to the next video. Thank you."
    ". Okay."

The third one is why this module exists rather than being a tidiness
feature. It is a fabricated commitment, in the user's own apparent voice,
sitting next to a real Hindi sentence about an interview at six. Extraction
cannot tell it from the truth, and the result would be a task the user
never agreed to - which is the single worst thing this product can do.

## What this can and cannot do

It catches the stock phrases. It cannot catch an invented sentence that is
not stock, and nothing at this layer could: by the time text exists, the
evidence that the audio was silent is gone.

The real defence is upstream - the energy gate on the device, which simply
never uploads silence. This is the second line, for whatever the gate's
threshold lets through.

## Why whole-transcript matching only

Every rule here matches a COMPLETE transcript, never a substring. "Thank
you" inside a real conversation is real speech and must survive; a segment
whose entire content is "Thank you" after forty-five seconds of audio is
not. Substring matching would quietly delete genuine sentences, which is a
worse failure than keeping some junk, and it would do it invisibly.
"""

from __future__ import annotations

import re
import unicodedata

#: Complete transcripts that are, on their own, almost certainly invented.
#:
#: Each is matched against the whole normalised transcript. They are listed
#: in their spoken form; normalisation handles punctuation and case.
#:
#: Deliberately NOT included: anything that could carry meaning on its own.
#: "No", "Yes" and "Stop" are single words a person really might say into a
#: recorder, and losing one of those is worse than keeping some filler.
_STOCK_PHRASES: frozenset[str] = frozenset(
    {
        "thank you",
        "thank you very much",
        "thanks",
        "thanks for watching",
        "thank you for watching",
        "thanks for watching my video",
        "please subscribe",
        "please subscribe to my channel",
        "subscribe to my channel",
        "like and subscribe",
        "dont forget to subscribe",
        "see you in the next video",
        "im going to go to the next video",
        "im going to go to the next video thank you",
        "see you next time",
        "bye",
        "bye bye",
        "goodbye",
        "you",
        "okay",
        "ok",
        "mm",
        "mhm",
        "hmm",
        "uh",
        "um",
        "ah",
        "oh",
        "music",
        "applause",
        "silence",
        "blank audio",
        "inaudible",
        "foreign",
    }
)

#: Bracketed non-speech markers: [Music], (applause), ♪ ... ♪
_MARKER = re.compile(r"^[\[\(\{♪*]+.*[\]\)\}♪*]+$")

#: Apostrophes are REMOVED rather than replaced by a space, so that "I'm"
#: folds to "im" and not "i m". Getting this wrong silently stopped two
#: real hallucinations from matching, which is exactly how a blocklist
#: rots: it keeps passing its own tests while missing the thing it names.
_APOSTROPHE = re.compile(r"['‘’ʼ`´]")

#: Anything else that is not a letter, a digit or a space becomes a space.
_PUNCTUATION = re.compile(r"[^\w\s]", re.UNICODE)
_WHITESPACE = re.compile(r"\s+")


def normalise(text: str) -> str:
    """Fold a transcript to its comparable core.

    Unicode is normalised first so that a curly apostrophe in "don't"
    matches a straight one; Whisper emits both.
    """
    folded = unicodedata.normalize("NFKC", text).casefold()
    contracted = _APOSTROPHE.sub("", folded)
    stripped = _PUNCTUATION.sub(" ", contracted)
    return _WHITESPACE.sub(" ", stripped).strip()


def is_hallucinated(text: str | None) -> bool:
    """Whether this transcript is, in its entirety, invented filler.

    Returns False for anything empty - an empty transcript is already
    nothing and needs no further judgement - and for any text that merely
    contains a stock phrase among other words.
    """
    if not text:
        return False

    raw = text.strip()
    if _MARKER.match(raw):
        return True

    core = normalise(raw)
    if not core:
        # Punctuation only, such as Whisper's bare ".". Nothing was said.
        return True
    return core in _STOCK_PHRASES or _is_repeated_stock(core)


def _is_repeated_stock(core: str) -> bool:
    """Whether the whole transcript is one stock phrase, looped.

    Given silence Whisper often repeats itself - "Thank you. Thank you." -
    and the single-phrase list misses it, because the repetition is not
    itself a listed phrase. A real session caught exactly this one segment
    after the first pass had cleaned the rest.

    Still whole-transcript only: the text must consist of nothing BUT that
    phrase repeated, so "Thank you. I will send it Monday." is untouched.
    """
    words = core.split()
    for phrase in _STOCK_PHRASES:
        unit = phrase.split()
        if not unit or len(words) <= len(unit):
            continue
        if len(words) % len(unit):
            continue
        if all(
            words[i : i + len(unit)] == unit
            for i in range(0, len(words), len(unit))
        ):
            return True
    return False


def clean(text: str | None) -> str:
    """The transcript to store: the original, or empty if it was invented."""
    return "" if is_hallucinated(text) else (text or "")
