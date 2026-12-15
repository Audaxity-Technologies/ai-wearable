"""Canonical descriptions, for deciding when two items are the same thing.

`core/text.normalise` exists for *matching* - it strips punctuation so that
"Dr. Smith" and "Dr Smith" meet. That is right for search and wrong for
identity, and using it for identity cost us a real defect: the task key put
"Transfer -50 units" and "Transfer 50 units" in the same bucket, so one of two
genuinely different pieces of work was silently dropped.

Omi's rule for the same problem is deliberately **non-fuzzy**
(`utils/conversations/action_item_identity.py`): "Nothing fuzzy: no
embeddings, no similarity threshold." Two descriptions are the same when their
canonical forms are *equal*. What the canonical form normalises away is
presentation; what it keeps is anything that can change meaning:

- Unicode width and typography are normalised (full-width digits, smart quotes,
  the minus sign U+2212), because those are how a keyboard differed, not what
  was said.
- **Numeric signs, internal punctuation and separators are kept.** A minus
  sign is the difference between a refund and a charge; `v1.2` is not `v1-2`.
- Sentence punctuation and surrounding quotes are collapsed, because "Send the
  forms." and "Send the forms" are one sentence typed twice.
- Case is folded for ordinary text and **kept for code-bearing text**, where
  `make_build` and `Make_Build` may be two different symbols.

One deliberate departure. Their rule strips zero-width characters and the BOM
wholesale while retaining "Unicode joiners". Those overlap: U+200D is both. We
strip only the artefacts - the BOM and the zero-width space - and keep U+200C
and U+200D, which carry meaning in Devanagari and in emoji sequences. For a
product whose default timezone is Asia/Kolkata, dropping a zero-width
non-joiner is dropping a letter.
"""

from __future__ import annotations

import re
import unicodedata

#: Invisible characters that are artefacts of copying and pasting, never
#: content. Note what is absent: U+200C (ZWNJ) and U+200D (ZWJ).
_ARTEFACTS = str.maketrans({"﻿": None, "​": None})

#: Typographic variants that mean the same keystroke. The minus sign matters:
#: mapped to "-" so that a sign is preserved rather than discarded.
_TYPOGRAPHY = str.maketrans(
    {
        "‘": "'",
        "’": "'",
        "“": '"',
        "”": '"',
        "−": "-",
        "–": "-",
        "—": "-",
        " ": " ",
    }
)

_WHITESPACE = re.compile(r"\s+")

#: Punctuation that ends a sentence, stripped only from the ends of the whole
#: description. Internal punctuation is never touched.
_SENTENCE_ENDS = ".!?,;:\"'`“”‘’ \t"

#: Signals that a description carries code or identifiers, where case is
#: meaningful: brackets, underscores, path or namespace separators, backticks,
#: or an interior capital after a lowercase letter (camelCase).
_CODE_LIKE = re.compile(
    r"[(){}\[\]_`]|::|/|\\|[a-z][A-Z]"
)


def is_code_bearing(text: str) -> bool:
    """Whether case should be preserved in this description."""
    return bool(_CODE_LIKE.search(text))


def canonical_description(text: str) -> str:
    """The exact form two descriptions must share to be the same item.

    Not a similarity score. Equal or not equal.
    """
    if not text:
        return ""

    # NFKC folds full-width forms, ligatures and compatibility digits.
    folded = unicodedata.normalize("NFKC", text)
    folded = folded.translate(_ARTEFACTS).translate(_TYPOGRAPHY)
    folded = _WHITESPACE.sub(" ", folded).strip()
    folded = folded.strip(_SENTENCE_ENDS).strip()

    if not is_code_bearing(folded):
        folded = folded.casefold()
    return folded


def same_description(left: str, right: str) -> bool:
    """Identity, with nothing fuzzy about it."""
    first = canonical_description(left)
    second = canonical_description(right)
    # An empty canonical form identifies nothing: "..." is not an item, and
    # two of them are not the same item.
    return bool(first) and first == second
