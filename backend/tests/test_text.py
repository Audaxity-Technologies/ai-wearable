"""Quote verification: the 'nothing invented' guard."""

from __future__ import annotations

from app.core.text import extract_json_object, normalise, verify_quote

TRANSCRIPT = (
    "We need to finish the investor pitch by Friday. "
    "I'll work on the financial projections. "
    "Let's meet tomorrow at 5 PM and review the wearable prototype."
)


def test_exact_quote_verifies() -> None:
    assert verify_quote("I'll work on the financial projections.", TRANSCRIPT)


def test_punctuation_and_case_differences_still_verify() -> None:
    """Models normalise punctuation; that must not count as a hallucination."""
    assert verify_quote("ill work on the financial projections", TRANSCRIPT)
    assert verify_quote("I'LL WORK ON THE FINANCIAL PROJECTIONS", TRANSCRIPT)
    assert verify_quote("I’ll work on the financial projections", TRANSCRIPT)


def test_invented_quote_is_rejected() -> None:
    assert not verify_quote(
        "I'll call the lawyer about the trademark on Monday.", TRANSCRIPT
    )


def test_paraphrase_is_rejected() -> None:
    """A paraphrase is not a quote, even when it is a fair summary."""
    assert not verify_quote(
        "Manan agreed to handle the financial modelling work", TRANSCRIPT
    )


def test_empty_quote_is_rejected() -> None:
    assert not verify_quote("", TRANSCRIPT)
    assert not verify_quote("   ", TRANSCRIPT)


def test_normalise() -> None:
    assert normalise("  Hello,   World!  ") == "hello world"


def test_extract_json_from_code_fence() -> None:
    assert extract_json_object('```json\n{"a": 1}\n```') == '{"a": 1}'
    assert extract_json_object('```\n{"a": 1}\n```') == '{"a": 1}'


def test_extract_json_from_surrounding_prose() -> None:
    text = 'Sure! Here is the JSON:\n{"a": 1}\nHope that helps.'
    assert extract_json_object(text) == '{"a": 1}'


def test_extract_json_passes_through_clean_json() -> None:
    assert extract_json_object('{"a": 1}') == '{"a": 1}'


# --- Devanagari and Urdu -------------------------------------------------
#
# The app's primary user speaks Hindi and Urdu, so these are not an edge
# case. `\w` does not match Unicode combining marks, which silently deleted
# every vowel sign and let fabricated Hindi quotes pass verification.


def test_devanagari_vowel_signs_survive_normalisation() -> None:
    assert normalise("काम का.") == "काम का"


def test_words_distinguished_only_by_a_vowel_sign_stay_distinct() -> None:
    # काम (work), कम (less), कामा and कीमा all collapsed onto "क म" before.
    forms = {normalise(word) for word in ("काम", "कम", "कामा", "कीमा")}
    assert len(forms) == 4


def test_urdu_is_left_alone() -> None:
    assert normalise("کام ہو گیا!") == "کام ہو گیا"


def test_a_real_hindi_quote_still_verifies() -> None:
    assert verify_quote("मुझे कम पैसे चाहिए", "अच्छा, मुझे कम पैसे चाहिए भाई")


def test_a_fabricated_hindi_quote_is_refused() -> None:
    # "काम पैसा" was never said; "कम पैसे" was. One vowel sign apart, which
    # scored 0.919 on characters alone - above the 0.85 threshold.
    assert not verify_quote(
        "मुझे काम पैसा चाहिए", "अच्छा, मुझे कम पैसे चाहिए भाई"
    )


def test_a_fabricated_english_quote_is_still_refused() -> None:
    assert not verify_quote("I need work money", "I need less money")


def test_punctuation_drift_in_a_real_quote_is_still_tolerated() -> None:
    assert verify_quote("I'll send the deck.", "ok so I'll send the deck tomorrow")
