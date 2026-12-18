"""Admission gates: what may become a fact, and what a fact may overturn.

Three things are checked here that `confidence` could never express — how
settled a statement was, whether its owner is evidenced, and which of two
disagreeing statements is allowed to win.

See docs/OMI_ADOPTION_PLAN.md §A2-A4.
"""

from __future__ import annotations

from datetime import UTC, date, datetime

import pytest

from app.models.analysis import (
    OWNER_GROUP,
    OWNER_SELF,
    OWNER_UNKNOWN,
    AnalysisItem,
    ConversationAnalysis,
    DateResolution,
    DueDate,
    Participant,
    SpeechAct,
)
from app.models.domain import Participation, ParticipationRole, Session
from app.models.memory import Memory, MemoryBasis, MemoryKind
from app.repositories.json_repo import JsonRepository
from app.services.attribution import OwnerEvidence
from app.services.memory import MemoryService


@pytest.fixture
def repo(tmp_path) -> JsonRepository[Memory]:
    return JsonRepository(tmp_path / "memories.json", Memory)


@pytest.fixture
def service(repo) -> MemoryService:
    return MemoryService(memories=repo)


def make_session(day: int = 19, user_id: str = "manan") -> Session:
    return Session(
        user_id=user_id,
        tz="Asia/Kolkata",
        started_at=datetime(2026, 11, day, 11, 30, tzinfo=UTC),
        transcript="...",
    )


def item(
    title: str,
    *,
    act: SpeechAct = SpeechAct.COMMITMENT,
    owner: str = "Manan",
    project: str | None = "Investor pitch",
    due: str | None = None,
    supersedes: str | None = None,
) -> AnalysisItem:
    due_date = DueDate(resolution=DateResolution.NONE)
    if due:
        due_date = DueDate(
            raw=due,
            date=date.fromisoformat(due),
            resolution=DateResolution.CONFIDENT,
        )
    return AnalysisItem(
        title=title,
        act=act,
        owner=owner,
        source_quote=f"I'll handle {title.lower()}.",
        project=project,
        confidence=0.9,
        due=due_date,
        supersedes=supersedes,
    )


def analysis(
    session: Session,
    *,
    items: list[AnalysisItem] | None = None,
    participants: list[str] | None = None,
) -> ConversationAnalysis:
    return ConversationAnalysis(
        id=session.id,
        session_id=session.id,
        items=items or [],
        participants=[Participant(name=n) for n in (participants or [])],
    )


async def only_fact(service: MemoryService, user_id: str = "manan") -> Memory:
    facts = [
        row
        for row in await service.list_memories(user_id=user_id)
        if row.kind is MemoryKind.FACT and row.is_current
    ]
    assert len(facts) == 1, [f.content for f in facts]
    return facts[0]


# --- basis -----------------------------------------------------------------


@pytest.mark.parametrize(
    ("act", "expected"),
    [
        (SpeechAct.COMMITMENT, MemoryBasis.DECIDED),
        (SpeechAct.DECISION, MemoryBasis.DECIDED),
        (SpeechAct.ASSIGNMENT, MemoryBasis.OBSERVED),
        (SpeechAct.REQUIREMENT, MemoryBasis.OBSERVED),
    ],
)
async def test_how_settled_each_act_is(
    service: MemoryService, act: SpeechAct, expected: MemoryBasis
) -> None:
    session = make_session()
    await service.write_from_analysis(
        session, analysis(session, items=[item("Send the deck", act=act)])
    )
    assert (await only_fact(service)).basis is expected


async def test_a_suggestion_is_dropped_and_counted(
    service: MemoryService,
) -> None:
    """Counted so a prompt regression that relabels commitments is visible."""
    session = make_session()
    result = await service.write_from_analysis(
        session,
        analysis(
            session,
            items=[
                item("Send the deck", act=SpeechAct.SUGGESTION),
                item("Order the enclosure", act=SpeechAct.COMMITMENT),
            ],
        ),
    )
    assert result.dropped_proposed == 1
    assert (await only_fact(service)).name == "Order the enclosure"


# --- owner evidence --------------------------------------------------------


async def test_an_unresolvable_speaker_is_demoted_not_guessed(
    service: MemoryService,
) -> None:
    """Somebody said "I will" and two people could have been speaking.

    The task for this sentence becomes a question. Memory used to assert an
    owner for it anyway.
    """
    session = make_session()
    result = await service.write_from_analysis(
        session,
        analysis(
            session,
            items=[item("Send the deck", owner=OWNER_SELF)],
            participants=["Pulkit", "Manan"],
        ),
    )

    fact = await only_fact(service)
    assert result.demoted_owner_untrusted == 1
    assert fact.attributes["owner"] == OWNER_UNKNOWN
    assert fact.owner_evidence == OwnerEvidence.UNRESOLVED_SPEAKER.value
    # Demoted, not reassigned to the other person in the room.
    assert "Pulkit" not in fact.content


async def test_a_sole_speaker_keeps_the_owner(service: MemoryService) -> None:
    """No second speaker was detected, so "I will" was the account holder."""
    session = make_session()
    result = await service.write_from_analysis(
        session, analysis(session, items=[item("Send the deck", owner=OWNER_SELF)])
    )

    fact = await only_fact(service)
    assert result.demoted_owner_untrusted == 0
    assert fact.attributes["owner"] == OWNER_SELF
    assert fact.owner_evidence == OwnerEvidence.SOLE_SPEAKER.value


async def test_the_user_saying_they_were_alone_is_stronger_evidence(
    service: MemoryService,
) -> None:
    """User-stated participation is the one piece of evidence that is certain."""
    session = make_session()
    session.participants = [
        Participation(
            name="Manan", person_id="person-1", role=ParticipationRole.SELF
        )
    ]
    result = await service.write_from_analysis(
        session, analysis(session, items=[item("Send the deck", owner=OWNER_SELF)])
    )

    fact = await only_fact(service)
    assert result.demoted_owner_untrusted == 0
    assert fact.attributes["owner"] == OWNER_SELF
    assert fact.owner_evidence == OwnerEvidence.STATED_ALONE.value


async def test_the_literal_word_self_is_never_stored_unevidenced(
    service: MemoryService,
) -> None:
    """What this gate actually changed.

    `item.owner` was written straight through, so "whoever was speaking" in a
    two-person conversation became a memory reading "self committed to ...".
    The same sentence was already an open question on the task.
    """
    session = make_session()
    await service.write_from_analysis(
        session,
        analysis(
            session,
            items=[item("Send the deck", owner=OWNER_SELF)],
            participants=["Pulkit", "Manan"],
        ),
    )
    assert OWNER_SELF not in (await only_fact(service)).content


async def test_a_named_owner_is_untouched(service: MemoryService) -> None:
    session = make_session()
    await service.write_from_analysis(
        session,
        analysis(
            session,
            items=[item("Send the deck", owner="Pulkit")],
            participants=["Pulkit", "Manan"],
        ),
    )

    fact = await only_fact(service)
    assert fact.attributes["owner"] == "Pulkit"
    assert fact.owner_evidence == OwnerEvidence.NAMED.value


async def test_evidence_is_recorded_even_when_it_changes_nothing(
    service: MemoryService,
) -> None:
    """An unknown owner the model gave and one we demoted must be told apart."""
    session = make_session()
    await service.write_from_analysis(
        session, analysis(session, items=[item("Send the deck", owner=OWNER_UNKNOWN)])
    )
    assert (await only_fact(service)).owner_evidence == OwnerEvidence.UNKNOWN.value


# --- what a fact may overturn ----------------------------------------------


async def test_a_restated_need_does_not_overturn_a_decision(
    service: MemoryService,
) -> None:
    """The gate this exists for.

    "We decided the deck ships Tuesday", then later "we need the deck by
    Friday". The second is a stated need, not a reversal, and before this it
    became the current answer to when the deck ships.
    """
    first = make_session(day=19)
    await service.write_from_analysis(
        first,
        analysis(
            first,
            items=[
                item("Ship the deck", act=SpeechAct.DECISION, due="2026-11-24")
            ],
        ),
    )
    decided = await only_fact(service)

    second = make_session(day=20)
    result = await service.write_from_analysis(
        second,
        analysis(
            second,
            items=[
                item(
                    "Ship the deck", act=SpeechAct.REQUIREMENT, due="2026-11-27"
                )
            ],
        ),
    )

    assert result.refused_to_close_decided == 1
    current = await only_fact(service)
    assert current.id == decided.id
    assert current.is_current
    assert current.attributes["due_date"] == "2026-11-24"
    # Not discarded: the conversation still counts as a mention, and the
    # quote is kept.
    assert current.mention_count == 2


async def test_a_decision_may_overturn_a_decision(
    service: MemoryService,
) -> None:
    """A real change of mind is what the bi-temporal rows exist to record."""
    first = make_session(day=19)
    await service.write_from_analysis(
        first,
        analysis(
            first,
            items=[
                item("Ship the deck", act=SpeechAct.DECISION, due="2026-11-24")
            ],
        ),
    )
    second = make_session(day=20)
    result = await service.write_from_analysis(
        second,
        analysis(
            second,
            items=[
                item("Ship the deck", act=SpeechAct.DECISION, due="2026-11-27")
            ],
        ),
    )

    assert result.refused_to_close_decided == 0
    assert result.conflicted
    current = await only_fact(service)
    assert current.attributes["due_date"] == "2026-11-27"


async def test_two_observed_statements_still_conflict(
    service: MemoryService,
) -> None:
    """Neither is authoritative, so neither wins silently."""
    first = make_session(day=19)
    await service.write_from_analysis(
        first,
        analysis(
            first,
            items=[
                item(
                    "Ship the deck", act=SpeechAct.REQUIREMENT, due="2026-11-24"
                )
            ],
        ),
    )
    second = make_session(day=20)
    result = await service.write_from_analysis(
        second,
        analysis(
            second,
            items=[
                item(
                    "Ship the deck", act=SpeechAct.REQUIREMENT, due="2026-11-27"
                )
            ],
        ),
    )

    assert result.refused_to_close_decided == 0
    assert result.conflicted


async def test_a_supersedes_hint_cannot_close_a_decision_either(
    service: MemoryService,
) -> None:
    """The other path into closing a row, gated the same way."""
    first = make_session(day=19)
    await service.write_from_analysis(
        first,
        analysis(
            first,
            items=[
                item("Ship the deck", act=SpeechAct.DECISION, due="2026-11-24")
            ],
        ),
    )
    decided = await only_fact(service)

    second = make_session(day=20)
    result = await service.write_from_analysis(
        second,
        analysis(
            second,
            items=[
                item(
                    "Deck deadline moved",
                    act=SpeechAct.REQUIREMENT,
                    due="2026-11-27",
                    supersedes="Ship the deck",
                )
            ],
        ),
    )

    assert result.refused_to_close_decided == 1
    kept = await service.get(decided.id)
    assert kept.is_current
    assert kept.valid_to is None


# --- merging ---------------------------------------------------------------


async def test_a_commitment_upgrades_a_stated_need(
    service: MemoryService,
) -> None:
    """Settledness is earned once, and only upwards."""
    first = make_session(day=19)
    await service.write_from_analysis(
        first,
        analysis(
            first, items=[item("Ship the deck", act=SpeechAct.REQUIREMENT)]
        ),
    )
    assert (await only_fact(service)).basis is MemoryBasis.OBSERVED

    second = make_session(day=20)
    await service.write_from_analysis(
        second,
        analysis(
            second, items=[item("Ship the deck", act=SpeechAct.COMMITMENT)]
        ),
    )
    assert (await only_fact(service)).basis is MemoryBasis.DECIDED


async def test_a_restatement_never_downgrades_a_decision(
    service: MemoryService,
) -> None:
    first = make_session(day=19)
    await service.write_from_analysis(
        first,
        analysis(first, items=[item("Ship the deck", act=SpeechAct.DECISION)]),
    )
    second = make_session(day=20)
    await service.write_from_analysis(
        second,
        analysis(
            second, items=[item("Ship the deck", act=SpeechAct.REQUIREMENT)]
        ),
    )
    assert (await only_fact(service)).basis is MemoryBasis.DECIDED


async def test_naming_the_owner_later_repairs_a_demotion(
    service: MemoryService,
) -> None:
    """How a demoted unknown is meant to be fixed: by better evidence."""
    first = make_session(day=19)
    await service.write_from_analysis(
        first,
        analysis(
            first,
            items=[item("Ship the deck", owner=OWNER_SELF)],
            participants=["Pulkit", "Manan"],
        ),
    )
    assert (await only_fact(service)).attributes["owner"] == OWNER_UNKNOWN

    second = make_session(day=20)
    await service.write_from_analysis(
        second,
        analysis(
            second,
            items=[item("Ship the deck", owner="Pulkit")],
            participants=["Pulkit", "Manan"],
        ),
    )

    fact = await only_fact(service)
    assert fact.attributes["owner"] == "Pulkit"
    assert fact.owner_evidence == OwnerEvidence.NAMED.value


async def test_weaker_evidence_does_not_overwrite_a_named_owner(
    service: MemoryService,
) -> None:
    first = make_session(day=19)
    await service.write_from_analysis(
        first,
        analysis(
            first,
            items=[item("Ship the deck", owner="Pulkit")],
            participants=["Pulkit", "Manan"],
        ),
    )
    second = make_session(day=20)
    await service.write_from_analysis(
        second,
        analysis(
            second,
            items=[item("Ship the deck", owner=OWNER_SELF)],
            participants=["Pulkit", "Manan"],
        ),
    )

    assert (await only_fact(service)).attributes["owner"] == "Pulkit"


# --- subject ---------------------------------------------------------------


async def test_the_subject_is_the_project_when_there_is_one(
    service: MemoryService,
) -> None:
    session = make_session()
    await service.write_from_analysis(
        session,
        analysis(session, items=[item("Ship the deck", project="Investor pitch")]),
    )
    assert (await only_fact(service)).subject == "Investor pitch"


async def test_the_subject_falls_back_to_the_owner_then_the_work(
    service: MemoryService,
) -> None:
    session = make_session()
    await service.write_from_analysis(
        session,
        analysis(
            session,
            items=[
                item("Ship the deck", project=None, owner="Pulkit"),
                item("Order the enclosure", project=None, owner=OWNER_UNKNOWN),
            ],
        ),
    )
    by_name = {
        row.name: row.subject
        for row in await service.list_memories(user_id="manan")
        if row.kind is MemoryKind.FACT
    }
    assert by_name["Ship the deck"] == "Pulkit"
    # Nothing names it but the work itself, which our facts always do - they
    # are items of work, not attributes of a person.
    assert by_name["Order the enclosure"] == "Order the enclosure"


async def test_people_and_projects_are_their_own_subject(
    service: MemoryService,
) -> None:
    session = make_session()
    await service.write_from_analysis(
        session,
        ConversationAnalysis(
            id=session.id,
            session_id=session.id,
            participants=[Participant(name="Pulkit")],
            projects=["Investor pitch"],
        ),
    )
    rows = {row.name: row for row in await service.list_memories(user_id="manan")}
    assert rows["Pulkit"].subject == "Pulkit"
    assert rows["Pulkit"].basis is MemoryBasis.OBSERVED
    assert rows["Investor pitch"].subject == "Investor pitch"
