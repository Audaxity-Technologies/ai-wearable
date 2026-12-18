"""Resolving "whoever was speaking" to a person.

The claim under test is the one the product is built on - who committed to
what - so these cover both directions:

- that a first-person commitment in a solo recording is attributed, which
  is the 83%-of-tasks-had-no-owner problem
- that it is NOT attributed when somebody else was in the room, which is
  the error that would matter: telling the user they promised something
  another person said
"""

from __future__ import annotations

import datetime as dt

import pytest

from app.models.analysis import (
    OWNER_GROUP,
    OWNER_SELF,
    OWNER_UNKNOWN,
    AnalysisItem,
    ConversationAnalysis,
    Participant,
    SpeechAct,
)
from app.models.domain import Participation, ParticipationRole, Session
from app.services.attribution import OwnerEvidence, resolve_owner


def session_with(*participants: Participation) -> Session:
    built = Session(
        user_id="manan",
        tz="Asia/Kolkata",
        started_at=dt.datetime(2026, 11, 26, 6, 0, tzinfo=dt.UTC),
    )
    built.participants = list(participants)
    return built


def analysis_with(owner: str, *speakers: str, absent: str = "") -> tuple:
    item = AnalysisItem(
        title="Send the contract",
        act=SpeechAct.COMMITMENT,
        owner=owner,
        source_quote="I'll send the contract tomorrow.",
    )
    people = [Participant(name=name, speaking=True) for name in speakers]
    if absent:
        people.append(Participant(name=absent, speaking=False))
    return item, ConversationAnalysis(
        id="a1", session_id="s1", items=[item], participants=people
    )


def test_a_solo_recording_attributes_the_speaker_to_the_user() -> None:
    """The 83% fix.

    "I have my interview at five" in a recording with one voice in it has
    exactly one possible owner, and reporting it as unknown was throwing
    away an answer that was never in doubt.
    """
    item, analysis = analysis_with(OWNER_SELF)
    owner, evidence, candidates = resolve_owner(item, analysis, session_with())

    assert owner == OWNER_SELF
    assert evidence is OwnerEvidence.SOLE_SPEAKER
    assert evidence.is_attributed
    assert candidates == []


def test_another_speaker_makes_it_a_question_not_a_guess() -> None:
    """The error that would matter.

    In a two-person conversation "I'll send it" is whoever said it, and we
    cannot hear who. Attributing it to the user tells them they promised
    something somebody else said - the costliest error this product makes.
    """
    item, analysis = analysis_with(OWNER_SELF, "Pulkit")
    owner, evidence, candidates = resolve_owner(item, analysis, session_with())

    assert owner == OWNER_UNKNOWN
    assert evidence is OwnerEvidence.UNRESOLVED_SPEAKER
    assert not evidence.is_attributed
    assert evidence.should_ask
    # ...and the app has something to ask WITH.
    assert candidates == ["you", "Pulkit"]


def test_the_user_saying_who_was_there_is_stronger_evidence() -> None:
    # Participation the user stated is the one certain piece of
    # attribution evidence, so an attribution resting on it is recorded
    # differently from one resting on a reading of the transcript.
    item, analysis = analysis_with(OWNER_SELF)
    session = session_with(
        Participation(person_id="me", name="Manan", role=ParticipationRole.SELF)
    )
    owner, evidence, _ = resolve_owner(item, analysis, session)

    assert owner == OWNER_SELF
    assert evidence is OwnerEvidence.STATED_ALONE


def test_a_labelled_participant_blocks_attribution() -> None:
    # The user said Pulkit was there. That outranks the model not having
    # noticed him.
    item, analysis = analysis_with(OWNER_SELF)
    session = session_with(Participation(person_id="p1", name="Pulkit"))
    owner, evidence, candidates = resolve_owner(item, analysis, session)

    assert owner == OWNER_UNKNOWN
    assert evidence is OwnerEvidence.UNRESOLVED_SPEAKER
    assert "Pulkit" in candidates


def test_somebody_merely_mentioned_is_not_in_the_room() -> None:
    """Talking ABOUT Priya does not make her a candidate.

    Without this nearly every conversation becomes ambiguous, because
    people are named constantly, and the attribution would never fire.
    """
    item, analysis = analysis_with(OWNER_SELF, absent="Priya")
    session = session_with(
        Participation(
            person_id="p2", name="Priya", role=ParticipationRole.MENTIONED
        )
    )
    owner, evidence, _ = resolve_owner(item, analysis, session)

    assert owner == OWNER_SELF
    assert evidence.is_attributed


@pytest.mark.parametrize(
    ("owner", "expected", "evidence"),
    [
        ("Pulkit", "Pulkit", OwnerEvidence.NAMED),
        (OWNER_GROUP, OWNER_GROUP, OwnerEvidence.GROUP),
        (OWNER_UNKNOWN, OWNER_UNKNOWN, OwnerEvidence.UNKNOWN),
    ],
)
def test_what_the_model_already_settled_is_left_alone(
    owner: str, expected: str, evidence: OwnerEvidence
) -> None:
    item, analysis = analysis_with(owner, "Pulkit")
    got_owner, got_evidence, _ = resolve_owner(
        item, analysis, session_with()
    )

    assert got_owner == expected
    assert got_evidence is evidence


def test_an_unknown_owner_is_not_turned_into_a_question() -> None:
    # "The invoice needs to go out" has no owner and no candidates. An
    # absence is not a question, and offering one would be noise.
    item, analysis = analysis_with(OWNER_UNKNOWN, "Pulkit")
    _owner, evidence, candidates = resolve_owner(
        item, analysis, session_with()
    )

    assert not evidence.should_ask
    assert candidates == []
