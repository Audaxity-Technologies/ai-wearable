"""The filter must delete invented filler and nothing else.

The second half matters more than the first. Over-matching here deletes
real speech from a recording that cannot be made again, and does it
silently - so every test that proves something SURVIVES is guarding against
the more expensive failure.
"""

from __future__ import annotations

import pytest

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
