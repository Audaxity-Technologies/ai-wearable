"""The filter must delete invented filler and nothing else.

The second half matters more than the first. Over-matching here deletes
real speech from a recording that cannot be made again, and does it
silently - so every test that proves something SURVIVES is guarding against
the more expensive failure.
"""

from __future__ import annotations

import pytest

from app.services.transcription import hallucination
from app.services.transcription.hallucination import (
    clean,
    is_hallucinated,
    normalise,
)

# Every one of these came out of a real session on 2026-11-26, from
# forty-five second segments of a quiet room.
OBSERVED_IN_THE_WILD = [
    ". Thank you.",
    ". Okay.",
    "I'm going to go to the next video. Thank you.",
]


@pytest.mark.parametrize("text", OBSERVED_IN_THE_WILD)
def test_real_hallucinations_are_caught(text: str) -> None:
    assert is_hallucinated(text)


@pytest.mark.parametrize(
    "text",
    [
        "Thank you.",
        "thank you",
        "THANK YOU!",
        "  Thank you  ",
        "Thanks for watching!",
        "Please subscribe to my channel.",
        "Don't forget to subscribe!",
        "Bye bye.",
        "you",
        "Okay.",
        "Hmm.",
        "[Music]",
        "(applause)",
        "♪♪",
        ".",
        "...",
        " - ",
    ],
)
def test_stock_filler_is_discarded(text: str) -> None:
    assert is_hallucinated(text)


@pytest.mark.parametrize(
    "text",
    [
        # The whole point: a stock phrase inside real speech is real speech.
        "Thank you, I'll send the contract on Monday.",
        "Okay, so we agreed Pulkit handles compliance.",
        "I'm going to go to the next video shoot on Thursday",
        "Bye - oh wait, remind me about the invoice",
        # Short but meaningful. Losing these is the expensive mistake.
        "No.",
        "Yes, do it.",
        "Stop the order.",
        "Call Ravi.",
        # Hindi and Hinglish must be untouched by an English blocklist.
        "कल छे बजे इंटरव्यू है",
        "kal shaam ko bhej dunga",
        "theek hai",
        # A real sentence that merely mentions subscribing.
        "We should subscribe to the enterprise plan.",
    ],
)
def test_real_speech_survives(text: str) -> None:
    assert not is_hallucinated(text)


def test_empty_is_not_a_hallucination() -> None:
    # Nothing to judge; it is already empty.
    assert not is_hallucinated("")
    assert not is_hallucinated(None)


def test_curly_and_straight_apostrophes_match() -> None:
    assert is_hallucinated("Don’t forget to subscribe")
    assert is_hallucinated("Don't forget to subscribe")


def test_normalise_folds_case_and_punctuation() -> None:
    assert normalise("  Thank  YOU!! ") == "thank you"
    assert normalise("...") == ""


def test_clean_blanks_filler_and_preserves_speech() -> None:
    assert clean(". Thank you.") == ""
    kept = "Thank you, I'll send it Monday."
    assert clean(kept) == kept


def test_clean_preserves_the_original_text_exactly() -> None:
    # Not the normalised form - the transcript is evidence and every
    # citation downstream matches against its exact characters.
    original = "  Pulkit will send the forms.  "
    assert clean(original) == original


@pytest.mark.parametrize(
    "text",
    [
        "Thank you. Thank you.",
        "Thank you. Thank you. Thank you.",
        "Bye bye bye bye",
        "okay okay",
    ],
)
def test_a_looped_stock_phrase_is_discarded(text: str) -> None:
    # Whisper repeats itself on silence, and the single-phrase list misses
    # the repetition. This one survived a first cleaning pass in a real
    # session.
    assert is_hallucinated(text)


@pytest.mark.parametrize(
    "text",
    [
        "Thank you. Thank you for sending the contract.",
        "Okay okay, so Pulkit is doing compliance.",
        "Bye - call Ravi about the invoice first.",
    ],
)
def test_repetition_rule_does_not_eat_real_speech(text: str) -> None:
    assert not is_hallucinated(text)


# --- spans: invention mixed INTO real audio ---------------------------------


class _Span:
    """Minimal stand-in: `clean_spans` is typed structurally on `.text`."""

    def __init__(self, text: str) -> None:
        self.text = text

    def __repr__(self) -> str:  # pragma: no cover - debugging only
        return f"_Span({self.text!r})"


def test_filler_inside_a_real_segment_is_dropped() -> None:
    """The gap that put a fabricated commitment in front of the user.

    Judging only the whole segment left 12.8% of the real utterance index
    as known filler, and "I'm going to go to the next one." was labelled a
    commitment - shown to the user as something they had agreed to do.
    """
    spans = [
        _Span("So the interview is at five tomorrow."),
        _Span("I'm going to go to the next one."),
        _Span("I will send the contract before then."),
    ]
    kept = hallucination.clean_spans(spans)

    assert [s.text for s in kept] == [
        "So the interview is at five tomorrow.",
        "I will send the contract before then.",
    ]


def test_the_whole_segment_is_not_judged_by_one_bad_span() -> None:
    # Real speech must survive having filler next to it.
    spans = [_Span("Thank you."), _Span("Pulkit will handle the Android side.")]
    assert len(hallucination.clean_spans(spans)) == 1


def test_spans_are_never_edited_only_kept_or_dropped() -> None:
    # A sentence must never come back subtly altered.
    spans = [_Span("Thank you for sending the invoice on Monday.")]
    kept = hallucination.clean_spans(spans)
    assert [s.text for s in kept] == [
        "Thank you for sending the invoice on Monday."
    ]


def test_a_decoder_loop_is_caught_without_being_on_the_list() -> None:
    """Whisper's other failure mode is degeneration, not stock phrases.

    Observed verbatim in the index. A blocklist can never catch these
    because the looped fragment differs every time, so the rule is
    structural: an immediately repeated multi-word phrase covering most of
    the text.
    """
    assert hallucination.is_hallucinated(
        "I am going to go ahead and get a little bit of a little bit "
        "of a little bit of it"
    )
    assert hallucination.is_hallucinated(
        "we need to ship it we need to ship it we need to ship it"
    )


def test_a_repeated_single_word_is_not_a_loop() -> None:
    # "no no no" is a thing people say, and deleting a real refusal to
    # remove filler is the wrong trade.
    assert not hallucination.is_hallucinated("no no no no no no")
    assert not hallucination.is_hallucinated("yes yes yes")


def test_a_real_sentence_with_a_repeated_phrase_survives() -> None:
    assert not hallucination.is_hallucinated(
        "I will call on Monday, and if not Monday then Tuesday for sure"
    )
