"""BM25 and rank fusion (core/ranking.py).

The properties worth pinning are the two reasons the module exists — inverse
document frequency and length normalisation — plus the tie behaviour, because
an eval set that depends on repository iteration order is worthless.
"""

from __future__ import annotations

from app.core.ranking import Scorer, idf, ordinal_ranks, rrf, saturation, tokenise


def concepts(*terms: str) -> list[list[str]]:
    return [[term] for term in terms]


def scores(query: tuple[str, ...], docs: list[str], field: str = "text") -> list[float]:
    """Score one field of each doc, weight 1, so the arithmetic is visible."""
    scorer = Scorer([{field: doc} for doc in docs], concepts(*query))
    return [scorer.score(i, field, 1.0)[0] for i in range(len(docs))]


# --- tokenising -----------------------------------------------------------


def test_apostrophes_stay_inside_a_token() -> None:
    assert tokenise("don't ship it") == ["don't", "ship", "it"]


def test_punctuation_and_case_are_dropped() -> None:
    assert tokenise("Pitch, deck -- Friday!") == ["pitch", "deck", "friday"]


# --- the two things field weights could not see ---------------------------


def test_a_rare_term_outscores_a_ubiquitous_one() -> None:
    """The defect this fixes: term presence treats both as equal."""
    docs = [
        "pitch compliance",  # holds the rare term
        "pitch roadmap",
        "pitch hiring",
        "pitch pricing",
    ]
    rare = scores(("compliance",), docs)
    everywhere = scores(("pitch",), docs)
    assert rare[0] > max(everywhere)


def test_a_term_in_every_candidate_scores_nothing_useful() -> None:
    """It cannot discriminate, so it must not decide the order."""
    docs = ["alpha beta", "alpha gamma", "alpha delta"]
    assert max(scores(("alpha",), docs)) < 0.2


def test_a_short_field_beats_a_long_one_on_the_same_hit() -> None:
    docs = ["the deadline is Friday", "the deadline is Friday " + "filler " * 200]
    short, long = scores(("deadline",), docs)
    assert short > long


def test_repeating_a_term_saturates() -> None:
    once = saturation(1, 20, 20.0)
    many = saturation(10, 20, 20.0)
    assert many > once
    assert many < once * 3  # not linear in frequency


def test_an_absent_term_scores_nothing() -> None:
    assert saturation(0, 20, 20.0) == 0.0
    assert idf(0, 0) == 0.0


# --- fields are normalised against their own average ----------------------


def test_each_field_has_its_own_length_average() -> None:
    """A title hit is not discounted for being shorter than a transcript."""
    units = [
        {"title": "enclosure", "transcript": "enclosure " + "word " * 200},
        {"title": "something else entirely", "transcript": "word " * 200},
    ]
    scorer = Scorer(units, concepts("enclosure"))
    title, _ = scorer.score(0, "title", 1.0)
    transcript, _ = scorer.score(0, "transcript", 1.0)
    assert title > transcript


def test_a_missing_field_is_not_an_error() -> None:
    scorer = Scorer([{"title": "x"}, {"title": "y"}], concepts("x"))
    assert scorer.score(0, "transcript", 1.0) == (0.0, [])


# --- concepts -------------------------------------------------------------


def test_synonyms_within_one_concept_do_not_stack() -> None:
    """One idea, one contribution."""
    docs = ["pitch deck", "zzz"]
    both = Scorer([{"t": d} for d in docs], [["pitch", "deck"]])
    separate = Scorer([{"t": d} for d in docs], [["pitch"], ["deck"]])
    assert both.score(0, "t", 1.0)[0] < separate.score(0, "t", 1.0)[0]


def test_a_concept_scores_through_whichever_form_is_present() -> None:
    scorer = Scorer(
        [{"t": "investor deck"}, {"t": "unrelated"}], [["pitch", "deck"]]
    )
    score, matched = scorer.score(0, "t", 1.0)
    assert score > 0
    assert matched == ["deck"]  # reported as found, not as typed


def test_substring_hits_do_not_count() -> None:
    """Token matching is deliberate: a hit that is not a word is weak."""
    assert scores(("deck",), ["decking supplies", "zzz"])[0] == 0.0


# --- degenerate input -----------------------------------------------------


def test_an_empty_candidate_set_is_safe() -> None:
    scorer = Scorer([], concepts("x"))
    assert scorer.size == 0


def test_no_concepts_scores_zero() -> None:
    scorer = Scorer([{"t": "some text"}], [])
    assert scorer.score(0, "t", 1.0) == (0.0, [])


# --- ranks and fusion -----------------------------------------------------


def test_a_tie_group_spreads_over_the_positions_it_occupies() -> None:
    """Not a shared rank: see the module docstring for what that broke."""
    assert ordinal_ranks([5.0, 5.0, 1.0], ["a", "b", "c"]) == [0, 1, 2]


def test_ties_break_on_identity_not_position() -> None:
    assert ordinal_ranks([5.0, 5.0], ["b", "a"]) == [1, 0]


def test_rank_order_is_independent_of_input_order() -> None:
    """Shuffling the candidate list must not reorder the results."""
    scores = {"a": (3.0, 1.0), "b": (3.0, 1.0), "c": (1.0, 9.0)}
    forward = dict(
        zip(
            "abc",
            rrf(
                [scores[i][0] for i in "abc"],
                [scores[i][1] for i in "abc"],
                keys=list("abc"),
            ),
        )
    )
    backward = dict(
        zip(
            "cba",
            rrf(
                [scores[i][0] for i in "cba"],
                [scores[i][1] for i in "cba"],
                keys=list("cba"),
            ),
        )
    )
    assert forward == backward


def test_a_large_tie_group_cannot_swamp_a_strong_single_ranker() -> None:
    """The regression that motivated ordinal ranks.

    Twenty near-identical conversations tie on the signal ranker. The one
    document the keyword ranker put first must still reach the window.
    """
    crowd = 20
    signal = [5.0] * crowd + [1.0]
    keyword = [0.1] * crowd + [9.0]
    keys = [f"crowd-{i:02d}" for i in range(crowd)] + ["answer"]
    fused = rrf(signal, keyword, keys=keys)
    assert fused[-1] > min(fused[:crowd])


def test_either_ranker_can_carry_a_result_to_the_top() -> None:
    """The point of fusing: agreement is not required, only strength."""
    signal = [10.0, 1.0, 1.0]
    keyword = [0.0, 9.0, 0.0]
    fused = rrf(signal, keyword, keys=list("abc"))
    assert fused[0] > fused[2]
    assert fused[1] > fused[2]


def test_agreement_beats_a_single_strong_ranker() -> None:
    """Second by both rankers outranks first by one and last by the other.

    This is the whole reason for fusing ranks rather than averaging scores: a
    result neither ranker hates is a safer answer than one only half the
    system believes in.
    """
    #        steady  lopsided  filler  filler
    signal = [3.0, 4.0, 2.0, 1.0]
    keyword = [3.0, 0.0, 2.0, 1.0]
    fused = rrf(signal, keyword, keys=list("abcd"))
    assert fused[0] > fused[1]


def test_fusion_ignores_scale() -> None:
    keys = list("abc")
    small = rrf([1.0, 2.0, 3.0], [3.0, 2.0, 1.0], keys=keys)
    large = rrf([100.0, 200.0, 300.0], [3.0, 2.0, 1.0], keys=keys)
    assert small == large


def test_mismatched_rankings_are_refused() -> None:
    try:
        rrf([1.0, 2.0], [1.0], keys=list("ab"))
    except ValueError:
        return
    raise AssertionError("expected ValueError")
