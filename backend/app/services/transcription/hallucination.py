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

Every rule here matches a COMPLETE unit of text, never a substring. "Thank
you" inside a real conversation is real speech and must survive; a segment
whose entire content is "Thank you" after forty-five seconds of audio is
not. Substring matching would quietly delete genuine sentences, which is a
worse failure than keeping some junk, and it would do it invisibly.

## Spans are units too, and missing that cost us

Running this only on the whole segment left 12.8% of the utterance index as
known filler. Whisper does not confine its invention to wholly silent
segments: given a minute of patchy audio it returns real sentences AND a
sign-off, and the segment as a whole is then obviously not a stock phrase,
so every span survived. Several became `commitment` utterances, and from
there tasks, and from there approval cards - "I'm going to go to the next
one." presented to the user as something they had agreed to do.

A span is a complete unit of text with its own timestamps, so applying the
same whole-string rules to each one is the same discipline at a finer
grain, NOT the substring matching ruled out above. `clean_spans` does that.
"""

from __future__ import annotations

import re
import unicodedata
from typing import Protocol, TypeVar


class _HasText(Protocol):
    text: str


#: Any span-like object. Typed structurally so this module stays free of
#: model imports and can be used on a driver's spans or a stored segment's.
SpanT = TypeVar("SpanT", bound=_HasText)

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
        # Observed in the utterance index, where it had been labelled a
        # commitment. Nobody says this to another person; it is a caption
        # sign-off. Note what is NOT added alongside it: a bare "im going
        # to go" is something a person really says, and taking it would
        # cost a real sentence to remove filler.
        "im going to go to the next one",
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
    return (
        core in _STOCK_PHRASES
        or _is_repeated_stock(core)
        or _is_looping(core)
    )


#: A loop must repeat at least this many times before it is called one.
_LOOP_REPEATS = 3
#: ...and must account for at least this share of the text, so one stutter
#: inside a real sentence is not grounds for deleting the sentence.
#:
#: Set from the real case rather than by taste: the observed span "...get a
#: little bit of a little bit of a little bit of it" is 12 looped words out
#: of 21, which is 0.57. A rounder 0.6 would have missed the one example
#: this rule exists for.
_LOOP_COVERAGE = 0.5


def _is_looping(core: str) -> bool:
    """Whether the text is a decoder loop rather than speech.

    Whisper's other failure mode is not a stock phrase but degeneration:
    "I'm going to go ahead and get a little bit of a little bit of a little
    bit of..." - observed verbatim in the index. A blocklist can never
    catch these, because the looped fragment differs every time.

    The signal is structural: an immediately repeated multi-word phrase
    that accounts for most of the text. Deliberately NOT single words - "no
    no no" and "hello hello" are things people actually say, and a rule
    that deleted them would cost real speech to remove filler.
    """
    words = core.split()
    if len(words) < 6:
        return False
    for size in range(2, 6):
        for start in range(0, len(words) - size * _LOOP_REPEATS + 1):
            unit = words[start : start + size]
            # A unit of one word said twice is not a phrase. Without this,
            # "no no no no no no" reads as a two-word loop at full
            # coverage, and a real refusal gets deleted as filler.
            if len(set(unit)) < 2:
                continue
            runs = 1
            cursor = start + size
            while (
                cursor + size <= len(words)
                and words[cursor : cursor + size] == unit
            ):
                runs += 1
                cursor += size
            if (
                runs >= _LOOP_REPEATS
                and (runs * size) / len(words) >= _LOOP_COVERAGE
            ):
                return True
    return False


#: Consecutive spans carrying the same sentence before it reads as a stuck
#: decoder rather than a person repeating themselves.
#:
#: Three, from the real case: a segment of this project's own audio came
#: back as "What's up?" on four consecutive spans, then "How are you doing?"
#: on three, each span exactly two seconds long. Two in a row is something
#: people genuinely do - "sorry, sorry" - and deleting it would cost real
#: speech. Four would have let the three-run through.
_ECHO_RUN = 3


def _echoes(spans: list[SpanT]) -> set[int]:
    """Indexes of spans that are an earlier span said over again.

    `_is_looping` asks whether one span's text repeats *within itself*, and
    needs six words to do it. That is the wrong shape for the loop Whisper
    actually produced here: each span was three words, internally fine, and
    the repetition only exists when the spans are read in sequence.

    The first of a run is always kept. A decoder that locks on usually locks
    on to something that was said, and keeping one occurrence means this rule
    can delete an echo but never the sentence.
    """
    echoed: set[int] = set()
    run_start = 0
    for index in range(1, len(spans) + 1):
        same = (
            index < len(spans)
            and normalise(spans[index].text) == normalise(spans[run_start].text)
            and normalise(spans[run_start].text) != ""
        )
        if same:
            continue
        if index - run_start >= _ECHO_RUN:
            # Keep `run_start`, drop the rest of the run.
            echoed.update(range(run_start + 1, index))
        run_start = index
    return echoed


def clean_spans(spans: list[SpanT]) -> list[SpanT]:
    """Drop the spans that are invented, keeping the rest untouched.

    Each span is judged on its own complete text, by exactly the rules
    above. Nothing is edited: a span is kept whole or dropped whole, so a
    sentence can never come back subtly altered.

    One rule here reads across spans rather than within them, because a
    stuck decoder repeats itself a span at a time; see `_echoes`.
    """
    echoed = _echoes(spans)
    return [
        span
        for index, span in enumerate(spans)
        if index not in echoed and not is_hallucinated(span.text)
    ]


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
