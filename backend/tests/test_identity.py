"""Canonical identity. See docs/OMI_ADOPTION_PLAN.md §E8."""

from __future__ import annotations

import pytest

from app.core.identity import (
    canonical_description,
    is_code_bearing,
    same_description,
)
from app.services.tasks import task_dedupe_key


# --- the defect this exists for ----------------------------------------------


def test_a_numeric_sign_is_not_presentation() -> None:
    """The live bug. `normalise` dropped the minus, so a refund and a charge
    shared one key and one of them was silently lost."""
    assert not same_description("Transfer -50 units", "Transfer 50 units")
    assert task_dedupe_key("Transfer -50 units", "me", None) != task_dedupe_key(
        "Transfer 50 units", "me", None
    )


def test_internal_punctuation_can_change_meaning() -> None:
    assert not same_description("Deploy v1.2", "Deploy v1-2")
    assert not same_description("Pay 50,000", "Pay 50000")


def test_case_is_kept_where_it_is_a_symbol() -> None:
    """`make_build` and `Make_Build` may be two different things."""
    assert not same_description("Run make_build()", "Run Make_Build()")
    assert is_code_bearing("Run make_build()")
    assert is_code_bearing("open src/main.py")
    assert is_code_bearing("call getUser")


def test_case_is_folded_in_ordinary_prose() -> None:
    assert same_description("ship it", "Ship It")
    assert not is_code_bearing("send the compliance forms")


# --- what is presentation ----------------------------------------------------


def test_a_full_stop_does_not_make_a_second_task() -> None:
    assert same_description("Send the forms.", "Send the forms")
    assert same_description("Send the forms!", "  Send the forms  ")


def test_surrounding_quotes_are_presentation() -> None:
    assert same_description('"Send the forms"', "Send the forms")


def test_typographic_variants_are_the_same_keystroke() -> None:
    assert same_description("Don’t forget the forms", "Don't forget the forms")
    assert same_description("Pay −50", "Pay -50")


def test_full_width_digits_normalise() -> None:
    assert same_description("Deploy １２", "Deploy 12")


def test_collapsed_whitespace_is_presentation() -> None:
    assert same_description("Send  the\tforms", "Send the forms")


# --- the invisible characters, split deliberately ----------------------------


def test_a_bom_is_an_artefact() -> None:
    assert same_description("﻿Send the forms", "Send the forms")


def test_a_zero_width_space_is_an_artefact() -> None:
    assert same_description("Send the​ forms", "Send the forms")


def test_a_zero_width_non_joiner_is_a_letter() -> None:
    """Our deliberate departure.

    Omi strips zero-width characters wholesale while retaining "Unicode
    joiners", which overlap. For a product defaulting to Asia/Kolkata,
    dropping a ZWNJ is dropping part of a word.
    """
    assert not same_description("क‌ख", "कख")


def test_an_emoji_joiner_is_kept() -> None:
    family = "Plan \U0001f468‍\U0001f469‍\U0001f467 dinner"
    apart = "Plan \U0001f468\U0001f469\U0001f467 dinner"
    assert not same_description(family, apart)


# --- nothing fuzzy -----------------------------------------------------------


def test_a_rewording_is_a_different_item() -> None:
    """Their rule, and the point of it: equal or not equal, no threshold."""
    assert not same_description("Send the compliance forms", "Send compliance forms")
    assert not same_description("Email Pulkit", "Email Pulkit today")


def test_nothing_identifies_nothing() -> None:
    """A description that canonicalises to nothing is not an item, and two of
    them are not the same item."""
    assert canonical_description("...") == ""
    assert canonical_description("") == ""
    assert not same_description("...", "???")
    assert not same_description("", "")


@pytest.mark.parametrize("text", ["Send the forms", "Run make_build()", "Pay -50"])
def test_canonicalising_twice_changes_nothing(text: str) -> None:
    once = canonical_description(text)
    assert canonical_description(once) == once
