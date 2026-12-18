"""Rank fusion: BM25 over a candidate set, fused with the domain score.

Derived from Omi (`backend/utils/retrieval/hybrid.py`, BasedHardware/omi,
MIT licence) — the BM25 formulation and the Reciprocal Rank Fusion constant
are theirs. The concept grouping, competition ranking and the pure-function
shape are ours. See docs/OMI_ADOPTION_PLAN.md §B1.

## Why there are two rankers

`services/retrieval.py` scores a document by where a term appeared: a hit in a
title outweighs one buried in a transcript, a corroborated memory outranks a
one-off, a contradiction is pushed up. That is domain knowledge, and no
statistical ranker has access to it.

What it cannot know is how *surprising* a match is. Term presence × field
weight gives the same credit to a word appearing in every conversation as to
one appearing in two, and gives a long transcript more chances to match than a
precise title. Those are exactly the two things BM25 corrects:

    idf          a term in few documents is worth more than a common one
    length norm  a hit in a short document means more than one in a long one

`Scorer` folds both into one explainable number: BM25's idf and length
normalisation multiplied by the field weight the domain says a hit deserves —
which is BM25F. Where two rankings genuinely cannot be reduced to one score
(a vector ranker, later), `rrf` below fuses their *ranks* Scores from different formulas are not comparable —
one is a weighted count, the other a saturating sum of log-odds — but ranks
always are. That is what Reciprocal Rank Fusion exploits:

    fused(d) = Σ  1 / (k + rank_r(d))

A document ranked first by either ranker scores well; a document ranked
middling by both does not beat it. `k = 60` is the value from the original TREC
work and the one Omi uses: large enough that the top few positions are not
wildly separated, small enough that rank 1 still beats rank 20.

## Ranks are ordinal, and ties break on identity

The first version of this module gave tied scores a shared rank, on the
reasoning that equal evidence should rank equally. Measured against a crowd of
near-identical conversations, that is wrong and quietly defeats the fusion:
twenty documents tied at the top each receive the *first* position's weight,
so their fused score is identical and unbeatable, and the one document the
keyword ranker put first cannot enter the window at all. A tie group must
spread across the positions it occupies.

So ranks are ordinal, and ties break on a caller-supplied stable key — a row
id, never a list position. Determinism is what the eval set needs; it must not
be bought by making a tie group behave like one enormous first place.

## Why concepts, not terms

`services/paraphrase.py` expands "pitch" into {pitch, pitches, deck}. Scoring
each form separately would let a document mentioning both "pitch" and "deck"
score twice for one idea — the double-count `_score` already refuses. So BM25
here takes *concepts*: a list of surface forms per idea, contributing the best
single form's score and no more.

## Tokens, not substrings

`_score` matches substrings, so "deck" hits "decking". BM25 matches whole
tokens against the expanded form set. The difference is deliberate: a
substring hit that is not a word is weak evidence, and it still reaches the
result through the signal ranker's own rank. Nothing is lost by the stricter
statistical half.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence

#: Saturation of term frequency. Above this, repeating a word adds little.
K1 = 1.5

#: How much document length is normalised away. 0 = ignore length entirely,
#: 1 = divide out fully.
B = 0.75

#: Reciprocal Rank Fusion smoothing constant.
RRF_K = 60

_TOKEN = re.compile(r"[a-z0-9']+")


def tokenise(text: str) -> list[str]:
    """Lowercase word tokens. Apostrophes stay: "don't" is one token."""
    return _TOKEN.findall((text or "").lower())


def idf(matched: int, total: int) -> float:
    """How surprising it is that a form appeared, over `total` candidates.

    A form in every candidate carries almost no information *for this query*,
    whatever the wider corpus says. The +0.5 smoothing keeps the value finite
    when it is in all of them, and the `1 +` keeps it positive rather than
    letting a ubiquitous term score negatively and push a document down.
    """
    if total <= 0:
        return 0.0
    return math.log(1 + (total - matched + 0.5) / (matched + 0.5))


def saturation(
    count: int,
    length: int,
    average_length: float,
    *,
    k1: float = K1,
    b: float = B,
) -> float:
    """Term-frequency saturation with length normalisation.

    Saying a word twice means more than saying it once; saying it ten times
    does not mean five times as much. And a hit in a short title is stronger
    evidence than one in a long transcript, which `b` discounts.
    """
    if count <= 0 or length <= 0:
        return 0.0
    denominator = count + k1 * (1 - b + b * length / (average_length or 1.0))
    return (count * (k1 + 1)) / denominator


class Scorer:
    """Field-weighted BM25 over one query's candidate set.

    Built per query from every retrievable row, so document frequency is
    measured over the things that could have been returned. Each field is
    normalised against the average length of *that* field, which is what stops
    a transcript's length from being compared against a title's.

    `score` returns the matched surface forms alongside the number, because a
    result the user cannot interrogate is one this codebase will not ship.
    """

    def __init__(
        self,
        units: Sequence[Mapping[str, str]],
        concepts: Sequence[Sequence[str]],
    ) -> None:
        self._concepts = [list(forms) for forms in concepts]
        self._counts: list[dict[str, dict[str, int]]] = []
        self._lengths: list[dict[str, int]] = []

        forms = {form for group in self._concepts for form in group}
        totals: dict[str, int] = {}
        appearances: dict[str, int] = dict.fromkeys(forms, 0)

        for unit in units:
            counts: dict[str, dict[str, int]] = {}
            lengths: dict[str, int] = {}
            present: set[str] = set()
            for field, text in unit.items():
                tokens = tokenise(text)
                lengths[field] = len(tokens)
                totals[field] = totals.get(field, 0) + len(tokens)
                field_counts: dict[str, int] = {}
                for token in tokens:
                    if token in forms:
                        field_counts[token] = field_counts.get(token, 0) + 1
                counts[field] = field_counts
                present |= field_counts.keys()
            for form in present:
                appearances[form] += 1
            self._counts.append(counts)
            self._lengths.append(lengths)

        self._total = len(self._counts)
        self._idf = {
            form: idf(count, self._total) for form, count in appearances.items()
        }
        self._average = {
            field: total / self._total if self._total else 0.0
            for field, total in totals.items()
        }

    @property
    def size(self) -> int:
        return self._total

    def idf_of(self, form: str) -> float:
        return self._idf.get(form, 0.0)

    def score(
        self, index: int, field: str, weight: float
    ) -> tuple[float, list[str]]:
        """Score one unit's one field. Each concept contributes once."""
        counts = self._counts[index].get(field) or {}
        if not counts:
            return 0.0, []
        length = self._lengths[index].get(field, 0)
        average = self._average.get(field, 0.0)

        score = 0.0
        matched: list[str] = []
        for forms in self._concepts:
            best = 0.0
            best_form = ""
            for form in forms:
                count = counts.get(form)
                if not count:
                    continue
                value = self._idf.get(form, 0.0) * saturation(
                    count, length, average
                )
                if value > best:
                    best = value
                    best_form = form
            if best_form:
                score += weight * best
                matched.append(best_form)
        return score, matched


# --- rank fusion ----------------------------------------------------------
#
# Reserved for ROADMAP phase 1e, when embeddings arrive as a second ranker.
# Nothing calls it yet, deliberately: the defect measured in `Scorer`'s absence
# was that the keyword scorer had no idf, and fusing two rankings is not a fix
# for a broken ranking — it only outvotes it, and in a crowd of near-identical
# documents it loses that vote (see the tie-group test). Keep the code and the
# finding together; delete both if phase 1e lands another way.


def ordinal_ranks(scores: Sequence[float], keys: Sequence[str]) -> list[int]:
    """0-based positions, best first, ties broken by `keys`.

    Every item gets its own position, so a tie group spreads over the range it
    occupies instead of collapsing onto its best position. `keys` must be
    stable identities (row ids), so the order does not depend on how the
    candidates happened to be collected.
    """
    order = sorted(
        range(len(scores)), key=lambda i: (-scores[i], keys[i], i)
    )
    ranks = [0] * len(scores)
    for position, index in enumerate(order):
        ranks[index] = position
    return ranks


def rrf(
    *rankings: Sequence[float],
    keys: Sequence[str],
    k: int = RRF_K,
) -> list[float]:
    """Fuse score lists over the same items into one score, higher is better.

    Each ranking is a ranker's scores for the same `n` items in the same order;
    `keys` are those items' stable identities, used only to break ties. Only
    the induced ranks are used, so the rankers' scales need not agree — and
    must not be assumed to.
    """
    if not rankings:
        return []
    size = len(keys)
    if any(len(scores) != size for scores in rankings):
        raise ValueError("every ranking must score the same items as `keys`")

    fused = [0.0] * size
    for scores in rankings:
        for index, rank in enumerate(ordinal_ranks(scores, keys)):
            fused[index] += 1.0 / (k + rank + 1)
    return fused
