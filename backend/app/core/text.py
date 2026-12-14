"""Text normalisation and quote verification.

The "nothing invented" rule is enforced here: an extracted item whose
`source_quote` cannot be found in the transcript is dropped before it reaches
storage. That single check removes most hallucinated tasks, and it is what
lets the app show "why did you create this?" on every card.

Exact matching is too strict in practice - models normalise punctuation,
capitalisation and contractions - so matching is done on normalised text with a
bounded fuzzy fallback.
"""

from __future__ import annotations

import re
import unicodedata
from difflib import SequenceMatcher

#: Below this similarity a quote is treated as not present in the transcript.
SIMILARITY_THRESHOLD = 0.85

#: Below this share of matching WORDS a quote is treated as not present,
#: however similar the characters are.
#:
#: Character similarity alone is systematically more forgiving in
#: Devanagari than in English, because a vowel sign that changes the word
#: entirely is a one-character edit. Measured: swapping "कम" (less) for
#: "काम" (work) in a four-word sentence scored 0.919 and passed, while the
#: same substitution in English scored 0.765 and was correctly rejected.
#: Comparing words as units puts both languages on the same footing.
WORD_SIMILARITY_THRESHOLD = 0.7

_PUNCTUATION = re.compile(r"[^\w\s]")
_WHITESPACE = re.compile(r"\s+")


def _depunctuate(text: str) -> str:
    r"""Replace punctuation with spaces, keeping combining marks.

    `\w` does not match Unicode combining marks, so a regex built on it
    deletes every Devanagari vowel sign: "काम" (work) came out as "क म",
    and "काम", "कामा" and "कीमा" all collapsed onto the same key. That
    broke far more than search. Quote verification runs on normalised
    text, so a Hindi quote the speaker never said could match unrelated
    words and pass the "nothing invented" check - the one guarantee
    behind every card in the app.

    English takes the original regex path, which is faster and
    unaffected; only text with non-ASCII characters pays for the
    per-character category lookup.
    """
    if text.isascii():
        return _PUNCTUATION.sub(" ", text)
    return "".join(
        character
        if (
            character.isalnum()
            or character.isspace()
            or character == "_"
            # Mn/Mc/Me: vowel signs, nuktas, viramas - part of the word.
            or unicodedata.category(character)[0] == "M"
        )
        else " "
        for character in text
    )


def normalise(text: str) -> str:
    """Lowercase, drop punctuation, collapse whitespace."""
    lowered = text.lower().replace("’", "'").replace("“", '"').replace("”", '"')
    stripped = _depunctuate(lowered)
    return _WHITESPACE.sub(" ", stripped).strip()


def _best_match(quote: str, transcript: str) -> tuple[float, float]:
    """(character ratio, word ratio) for the best-matching window."""
    needle = normalise(quote)
    haystack = normalise(transcript)
    if not needle or not haystack:
        return 0.0, 0.0
    if needle in haystack:
        return 1.0, 1.0

    needle_words = needle.split()
    haystack_words = haystack.split()
    window = len(needle_words)
    if window == 0 or window > len(haystack_words):
        # Quote is longer than the transcript: compare whole strings.
        return (
            SequenceMatcher(None, needle, haystack).ratio(),
            SequenceMatcher(None, needle_words, haystack_words).ratio(),
        )

    best = 0.0
    best_words = 0.0
    # Slide a window of the quote's length across the transcript. Bounded by
    # transcript length, which is a single conversation, so this stays cheap.
    for start in range(len(haystack_words) - window + 1):
        chunk = haystack_words[start : start + window]
        ratio = SequenceMatcher(None, needle, " ".join(chunk)).ratio()
        if ratio > best:
            best = ratio
            # Only recomputed when the character ratio improves, so the
            # extra check costs little.
            best_words = SequenceMatcher(None, needle_words, chunk).ratio()
            if best >= 0.99:
                break
    return best, best_words


def quote_similarity(quote: str, transcript: str) -> float:
    """Best similarity between `quote` and any same-length window of text.

    Returns 1.0 on an exact (normalised) substring match.
    """
    return _best_match(quote, transcript)[0]


def verify_quote(quote: str, transcript: str) -> bool:
    """True if `quote` plausibly appears in `transcript`."""
    if not quote.strip():
        return False
    characters, words = _best_match(quote, transcript)
    return (
        characters >= SIMILARITY_THRESHOLD
        and words >= WORD_SIMILARITY_THRESHOLD
    )


def extract_json_object(text: str) -> str:
    """Pull the JSON object out of a model response.

    Handles code fences and stray prose around the object, which models emit
    even when asked not to.
    """
    stripped = text.strip()
    if stripped.startswith("```"):
        # ```json\n{...}\n```
        fenced = re.sub(r"^```[a-zA-Z]*\s*", "", stripped)
        fenced = re.sub(r"\s*```$", "", fenced)
        stripped = fenced.strip()

    if stripped.startswith("{"):
        return stripped

    start = stripped.find("{")
    end = stripped.rfind("}")
    if start != -1 and end != -1 and end > start:
        return stripped[start : end + 1]
    return stripped
