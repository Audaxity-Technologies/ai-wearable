"""The names a segment is likely to contain, for the transcriber.

Each segment (10-300 s) is transcribed on its own, so a name the first
segment heard correctly ("Pulkit") can come back as "Pull kit" in the next.
Carrying the previous segment's *text* forward does not fix this: Whisper's
`prompt` is a continuation prompt, and on this project's Hindi audio feeding
it text made decoding worse (`docs/STT_LANGUAGE_DECISION.md`). Gemini
Transcribe takes no text context at all.

What it does take is `custom_vocabulary`, a real term list. So the context
that crosses a segment boundary is the *terms*: names already heard earlier
in this same conversation first (most likely to come up again), then the
people this user already knows. Drivers without a term list ignore it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

#: Gemini Transcribe's documented ceiling.
MAX_TERMS = 1_000

#: A capitalised word that is not the first word of a sentence.
_AFTER_WORD = re.compile(r"(?<=[a-z0-9,;:] )([A-Z][a-zA-Z'\-]{2,})")

#: Capitalised words that are grammar, not names.
_COMMON = frozenset(
    {
        "I", "I'm", "I'll", "I've", "I'd", "Okay", "OK", "Yes", "No", "The",
        "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday",
        "Sunday", "January", "February", "March", "April", "May", "June",
        "July", "August", "September", "October", "November", "December",
        "English", "Hindi", "God", "Sir", "Madam", "Mr", "Mrs", "Ms", "Dr",
    }
)


def heard_names(texts: Iterable[str]) -> list[str]:
    """Proper nouns in earlier text, most recent first, without repeats.

    Deliberately narrow: a capitalised word in mid-sentence. That misses a
    name that only ever starts a sentence, and that is the safe direction -
    a wrong term biases the transcriber towards a word nobody said.
    """
    seen: dict[str, None] = {}
    for text in reversed(list(texts)):
        for match in _AFTER_WORD.findall(text or ""):
            if match not in _COMMON:
                seen.setdefault(match, None)
    return list(seen)


def segment_vocabulary(
    *, earlier_texts: Iterable[str], known_names: Iterable[str]
) -> tuple[str, ...]:
    """Terms for one segment: this conversation's names, then the user's."""
    terms: dict[str, None] = {}
    for term in [*heard_names(earlier_texts), *known_names]:
        term = (term or "").strip()
        if 1 < len(term) <= 60:
            terms.setdefault(term, None)
        if len(terms) >= MAX_TERMS:
            break
    return tuple(terms)
