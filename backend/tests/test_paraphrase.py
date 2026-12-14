"""Query expansion: plurals, synonyms, and the same word in another script."""

from __future__ import annotations

from app.services.paraphrase import (
    ALIAS,
    EXACT,
    INFLECTION,
    expand,
    expansions_for,
    stem,
)


# --- stemming ------------------------------------------------------------


def test_a_plural_finds_the_singular() -> None:
    # Matching is by substring, so the singular finds both forms.
    assert stem("interviews") == "interview"


def test_a_y_plural_is_restored() -> None:
    assert stem("deliveries") == "delivery"


def test_a_stem_too_short_to_be_specific_is_refused() -> None:
    # "part" would hit "apartment" and "department".
    assert stem("parts") is None


def test_a_word_that_is_not_plural_is_left_alone() -> None:
    assert stem("money") is None


# --- weighting -----------------------------------------------------------


def test_the_typed_word_outranks_everything_it_expands_to() -> None:
    forms = expand("pitch")
    assert forms["pitch"] == EXACT
    assert all(weight < EXACT for form, weight in forms.items() if form != "pitch")


def test_an_inflection_outranks_a_synonym() -> None:
    assert INFLECTION > ALIAS


# --- synonyms ------------------------------------------------------------


def test_the_case_the_retrieval_docstring_predicted() -> None:
    # "revisit when 'what did we decide about the pitch' starts missing
    # 'investor deck'".
    assert "deck" in expand("pitch")


def test_synonyms_work_in_both_directions() -> None:
    assert "pitch" in expand("deck")


def test_unrelated_words_are_not_linked() -> None:
    assert "doctor" not in expand("invoice")


# --- across scripts ------------------------------------------------------
#
# The owner speaks Hindi, Urdu and English in one sentence, and Whisper
# transcribes each in its own script. A search in one should find all.


def test_english_finds_devanagari() -> None:
    assert "पैसे" in expand("money")


def test_english_finds_urdu() -> None:
    assert "کام" in expand("work")


def test_devanagari_finds_english() -> None:
    assert "work" in expand("काम")


def test_a_latin_transliteration_finds_both_scripts() -> None:
    # What someone actually types on a phone keyboard.
    forms = expand("kaam")
    assert "काम" in forms and "کام" in forms


def test_a_word_in_two_groups_expands_to_both() -> None:
    # "कल" is both yesterday and tomorrow; the tense decides, not this table.
    forms = expand("कल")
    assert "tomorrow" in forms and "yesterday" in forms


# --- showing the working -------------------------------------------------


def test_expansions_are_reported_for_the_user() -> None:
    reported = expansions_for(["pitch"])
    assert "deck" in reported["pitch"]


def test_a_term_taken_literally_has_nothing_to_explain() -> None:
    assert expansions_for(["zxqv"]) == {}


def test_a_short_root_still_reaches_its_synonyms() -> None:
    # "bill" is too short to search as a substring, but it is still the way
    # "bills" finds "invoice".
    assert "invoice" in expand("bills")


def test_a_short_root_is_not_searched_on_its_own() -> None:
    assert "part" not in expand("parts")
