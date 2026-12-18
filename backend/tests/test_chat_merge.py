"""Folding a follow-up into what the thread already narrowed to.

The merge is the whole conversational layer, so it gets the scrutiny. Two
properties matter more than the rest:

- a dimension the user mentions REPLACES what was there
- a dimension they do not mention is INHERITED, and is reported as such

The second is the dangerous one. Silent inheritance means the user reads a
narrowed answer as covering everything, which is the system inventing
scope on their behalf. Several tests below exist only to prove the origin
is reported honestly.
"""

from __future__ import annotations

import datetime as dt

import pytest

from app.models.analysis import SpeechAct
from app.models.chat import FilterOrigin
from app.models.questions import QuestionKind, ResolvedQuestion, ResolvedTimeRange
from app.services.chat import merge


def a_range(label: str, day: int) -> ResolvedTimeRange:
    return ResolvedTimeRange(
        start=dt.datetime(2026, 11, day, tzinfo=dt.UTC),
        end=dt.datetime(2026, 11, day + 1, tzinfo=dt.UTC),
        label=label,
    )


def question(**kwargs) -> ResolvedQuestion:
    kwargs.setdefault("text", "q")
    kwargs.setdefault("kind", QuestionKind.RELATIONSHIP)
    return ResolvedQuestion(**kwargs)


def chip(filters, dimension):
    return next((f for f in filters if f.dimension == dimension), None)


def test_an_unmentioned_dimension_is_inherited() -> None:
    previous = question(
        person_ids=["p1"], person_names=["Pulkit"], time_range=a_range("last week", 16)
    )
    current = question(person_ids=["p2"], person_names=["Manav"])

    merged, filters = merge(previous, current)

    assert merged.person_names == ["Manav"]
    assert merged.time_range is not None
    assert merged.time_range.label == "last week"
    assert chip(filters, "time").origin is FilterOrigin.INHERITED
    assert chip(filters, "people").origin is FilterOrigin.SAID


def test_a_mentioned_dimension_replaces() -> None:
    previous = question(time_range=a_range("last week", 16))
    current = question(time_range=a_range("yesterday", 25))

    merged, filters = merge(previous, current)

    assert merged.time_range.label == "yesterday"
    assert chip(filters, "time").origin is FilterOrigin.SAID


def test_the_frame_is_inherited_but_not_the_topic() -> None:
    """People, days, places and acts carry. The words do not.

    The text filter is the QUESTION rather than the frame, and carrying
    it forward was harmful in every case seen in real use - most clearly
    when "Do you know pulkit" inherited "after tomorrow" from three turns
    earlier and answered with a chemistry assignment.
    """
    previous = question(
        person_ids=["p1"],
        person_names=["Pulkit"],
        time_range=a_range("last week", 16),
        place="office",
        acts=[SpeechAct.COMMITMENT],
        terms=["pitch"],
    )
    # A follow-up that narrows nothing new at all.
    merged, filters = merge(previous, question())

    assert merged.person_names == ["Pulkit"]
    assert merged.time_range.label == "last week"
    assert merged.place == "office"
    assert merged.acts == [SpeechAct.COMMITMENT]
    assert merged.terms == []
    assert all(f.origin is FilterOrigin.INHERITED for f in filters)


def test_a_new_topic_replaces_the_old_one() -> None:
    previous = question(terms=["pitch"], person_names=["Pulkit"])
    merged, _ = merge(previous, question(terms=["invoice"]))

    assert merged.terms == ["invoice"]
    assert merged.person_names == ["Pulkit"]


def test_nothing_is_inherited_without_a_previous_turn() -> None:
    merged, filters = merge(None, question(person_names=["Manav"]))

    assert merged.person_names == ["Manav"]
    assert merged.time_range is None
    assert [f.origin for f in filters] == [FilterOrigin.SAID]


def test_a_dropped_dimension_is_cleared_and_not_inherited() -> None:
    # The user removed the chip. That has to mean "stop filtering by
    # this", not "ask me again next turn".
    previous = question(
        person_names=["Pulkit"], time_range=a_range("last week", 16)
    )
    merged, filters = merge(previous, question(), drop=["time"])

    assert merged.time_range is None
    assert chip(filters, "time") is None
    assert merged.person_names == ["Pulkit"]


def test_dropping_a_dimension_the_user_just_said_also_clears_it() -> None:
    # Dropping wins over the current turn too. The chip is the user's most
    # recent instruction.
    current = question(place="office")
    merged, filters = merge(None, current, drop=["place"])

    assert merged.place is None
    assert chip(filters, "place") is None


def test_about_self_travels_with_the_people_dimension() -> None:
    previous = question(about_self=True)
    merged, filters = merge(previous, question())

    assert merged.about_self is True
    assert chip(filters, "people").label == "you"


def test_actionable_only_travels_with_acts() -> None:
    previous = question(actionable_only=True)
    merged, filters = merge(previous, question())

    assert merged.actionable_only is True
    assert chip(filters, "acts").label == "commitments"


def test_naming_a_person_does_not_disturb_the_other_filters() -> None:
    previous = question(
        person_names=["Pulkit"],
        time_range=a_range("last week", 16),
        acts=[SpeechAct.COMMITMENT],
    )
    merged, _ = merge(previous, question(person_names=["Manav"]))

    assert merged.person_names == ["Manav"]
    assert merged.acts == [SpeechAct.COMMITMENT]
    assert merged.time_range.label == "last week"


def test_filters_without_a_label_are_not_shown() -> None:
    # An empty people list with about_self False has nothing to say, and a
    # blank chip would be worse than none.
    merged, filters = merge(None, question())
    assert filters == []


def test_the_merge_does_not_mutate_either_input() -> None:
    # The thread keeps the previous plan; a merge that edited it in place
    # would quietly rewrite history.
    previous = question(person_names=["Pulkit"], time_range=a_range("last week", 16))
    current = question(person_names=["Manav"])
    before_previous = previous.model_dump()
    before_current = current.model_dump()

    merge(previous, current)

    assert previous.model_dump() == before_previous
    assert current.model_dump() == before_current


@pytest.mark.parametrize(
    "dimension", ["people", "time", "place", "acts"]
)
def test_each_dimension_can_be_dropped_individually(dimension: str) -> None:
    previous = question(
        person_names=["Pulkit"],
        time_range=a_range("last week", 16),
        place="office",
        acts=[SpeechAct.COMMITMENT],
        terms=["pitch"],
    )
    _merged, filters = merge(previous, question(), drop=[dimension])

    assert chip(filters, dimension) is None
    # Everything else survives: dropping one chip is not a reset. Four
    # dimensions are inheritable and `text` is not, so dropping one of
    # the four leaves three.
    assert len(filters) == 3
