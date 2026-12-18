"""Layers, the adjudication deadline, and the one terminal route.

Every intake starts short-term; only `_promote` writes long-term; only
`_retire` ends a memory's life. See docs/OMI_ADOPTION_PLAN.md §A1.
"""

from __future__ import annotations

import datetime as dt
from datetime import UTC, date, datetime

import pytest

from app.models.analysis import (
    AnalysisItem,
    ConversationAnalysis,
    DateResolution,
    DueDate,
    Participant,
    SpeechAct,
)
from app.models.domain import Session
from app.models.memory import (
    ADJUDICATION_DAYS,
    Memory,
    MemoryKind,
    MemoryLayer,
)
from app.repositories.json_repo import JsonRepository
from app.services.memory import (
    PROMOTED_CORROBORATED,
    PROMOTED_CORRECTED,
    PROMOTED_DECIDED,
    PROMOTED_USER_CONFIRMED,
    RETIRED_CORRECTED,
    RETIRED_RESOLVED,
    RETIRED_SUPERSEDED,
    MemoryService,
)


@pytest.fixture
def repo(tmp_path) -> JsonRepository[Memory]:
    return JsonRepository(tmp_path / "memories.json", Memory)


@pytest.fixture
def service(repo) -> MemoryService:
    return MemoryService(memories=repo)


def make_session(day: int = 19) -> Session:
    return Session(
        user_id="manan",
        tz="Asia/Kolkata",
        started_at=datetime(2026, 11, day, 11, 30, tzinfo=UTC),
        transcript="...",
    )


def item(
    title: str = "Ship the deck",
    *,
    act: SpeechAct = SpeechAct.COMMITMENT,
    owner: str = "Pulkit",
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
        project="Investor pitch",
        confidence=0.9,
        due=due_date,
        supersedes=supersedes,
    )


def analysis(session: Session, *, items=None, participants=None, projects=None):
    return ConversationAnalysis(
        id=session.id,
        session_id=session.id,
        items=items or [],
        participants=[Participant(name=n) for n in (participants or [])],
        projects=projects or [],
    )


async def facts(service: MemoryService) -> list[Memory]:
    return [
        row
        for row in await service.list_memories(user_id="manan")
        if row.kind is MemoryKind.FACT
    ]


# --- intake ----------------------------------------------------------------


async def test_everything_arrives_short_term(service: MemoryService) -> None:
    """No exceptions, and no call site may choose otherwise."""
    session = make_session()
    await service.write_from_analysis(
        session,
        analysis(
            session,
            items=[item(), item("Order the enclosure", due="2026-11-24")],
            participants=["Pulkit"],
            projects=["Investor pitch"],
        ),
    )

    rows = await service.list_memories(user_id="manan")
    assert len(rows) == 4
    assert {row.layer for row in rows} == {MemoryLayer.SHORT_TERM}
    assert all(row.promotion_basis == "" for row in rows)


async def test_intake_sets_a_deadline_not_an_expiry(
    service: MemoryService,
) -> None:
    session = make_session()
    await service.write_from_analysis(session, analysis(session, items=[item()]))

    row = (await facts(service))[0]
    assert row.adjudicate_by == session.started_at + dt.timedelta(
        days=ADJUDICATION_DAYS
    )
    # Nothing about the deadline changes what the row answers.
    assert row.is_current
    assert row.valid_to is None


async def test_passing_the_deadline_hides_nothing(
    service: MemoryService, monkeypatch
) -> None:
    """"An adjudication deadline, not a delete timer."

    The row is overdue a judgement. It is not overdue for deletion, and a
    search must still find it.
    """
    session = make_session()
    await service.write_from_analysis(session, analysis(session, items=[item()]))

    later = session.started_at + dt.timedelta(days=ADJUDICATION_DAYS + 5)
    monkeypatch.setattr("app.models.memory.utc_now", lambda: later)

    row = (await facts(service))[0]
    assert row.needs_adjudication
    assert row.is_current
    assert await service.search("deck", user_id="manan")


# --- promotion ---------------------------------------------------------------


async def test_a_second_conversation_promotes(service: MemoryService) -> None:
    """One conversation is an assertion; two independent ones are a pattern."""
    first = make_session(day=19)
    await service.write_from_analysis(first, analysis(first, items=[item()]))
    assert (await service.adjudicate("manan")).promoted == []

    second = make_session(day=21)
    await service.write_from_analysis(second, analysis(second, items=[item()]))
    result = await service.adjudicate("manan")

    assert len(result.promoted) == 1
    assert result.by_rule == {PROMOTED_CORROBORATED: 1}
    row = (await facts(service))[0]
    assert row.layer is MemoryLayer.LONG_TERM
    assert row.promotion_basis == PROMOTED_CORROBORATED
    assert row.promoted_at is not None
    # Promoted rows are no longer awaiting a judgement.
    assert row.adjudicate_by is None


async def test_a_dated_decision_promotes_on_one_hearing(
    service: MemoryService,
) -> None:
    """The one shape where a single hearing is already checkable."""
    session = make_session()
    await service.write_from_analysis(
        session,
        analysis(
            session,
            items=[item(act=SpeechAct.DECISION, due="2026-11-27")],
        ),
    )
    result = await service.adjudicate("manan")
    assert result.by_rule == {PROMOTED_DECIDED: 1}


async def test_an_undated_decision_waits(service: MemoryService) -> None:
    session = make_session()
    await service.write_from_analysis(
        session, analysis(session, items=[item(act=SpeechAct.DECISION)])
    )
    result = await service.adjudicate("manan")
    assert result.promoted == []
    assert result.held == 1


async def test_a_requirement_heard_once_waits(service: MemoryService) -> None:
    """Observed and uncorroborated is exactly what short-term is for."""
    session = make_session()
    await service.write_from_analysis(
        session,
        analysis(
            session,
            items=[item(act=SpeechAct.REQUIREMENT, due="2026-11-27")],
        ),
    )
    assert (await service.adjudicate("manan")).held == 1


async def test_a_correction_promotes(service: MemoryService) -> None:
    """A person edited it. Nothing outranks that."""
    session = make_session()
    await service.write_from_analysis(session, analysis(session, items=[item()]))
    row = (await facts(service))[0]

    await service.correct(row.id, content="Pulkit committed to: Ship the deck v2")
    result = await service.adjudicate("manan")
    assert result.by_rule.get(PROMOTED_CORRECTED) == 1


async def test_a_held_item_is_counted_as_overdue_not_dropped(
    service: MemoryService, monkeypatch
) -> None:
    """A growing count is how "the rules are too strict" becomes visible."""
    session = make_session()
    await service.write_from_analysis(session, analysis(session, items=[item()]))

    later = session.started_at + dt.timedelta(days=ADJUDICATION_DAYS + 1)
    monkeypatch.setattr("app.models.memory.utc_now", lambda: later)

    result = await service.adjudicate("manan")
    assert result.held == 1
    assert result.overdue == 1
    assert result.promoted == []
    assert len(await facts(service)) == 1


async def test_adjudicating_twice_promotes_once(service: MemoryService) -> None:
    first = make_session(day=19)
    second = make_session(day=21)
    await service.write_from_analysis(first, analysis(first, items=[item()]))
    await service.write_from_analysis(second, analysis(second, items=[item()]))

    assert len((await service.adjudicate("manan")).promoted) == 1
    assert (await service.adjudicate("manan")).promoted == []


async def test_one_users_memories_are_adjudicated_alone(
    service: MemoryService,
) -> None:
    mine = make_session(day=19)
    theirs = Session(
        user_id="pulkit",
        tz="UTC",
        started_at=datetime(2026, 11, 19, 11, 30, tzinfo=UTC),
        transcript="...",
    )
    for session in (mine, Session(**{**mine.model_dump(), "id": "s2"})):
        await service.write_from_analysis(session, analysis(session, items=[item()]))
    await service.write_from_analysis(theirs, analysis(theirs, items=[item()]))

    result = await service.adjudicate("pulkit")
    assert result.promoted == []
    assert result.held == 1


async def test_nothing_but_promotion_writes_long_term(
    service: MemoryService, repo
) -> None:
    """Their rule: no batch pass, call-site promotion or user-asserted fast
    track may bypass consolidation.

    Asserted against the source rather than the behaviour, because the
    behaviour is the thing a future change would quietly break.
    """
    import inspect

    import app.services.memory as module

    source = inspect.getsource(module)
    writers = [
        line.strip()
        for line in source.splitlines()
        if "MemoryLayer.LONG_TERM" in line and "#" not in line.split("MemoryLayer")[0]
    ]
    assert writers == ["memory.layer = MemoryLayer.LONG_TERM"]


# --- the one terminal route --------------------------------------------------


async def test_a_superseded_memory_is_archived_with_its_reason(
    service: MemoryService,
) -> None:
    first = make_session(day=19)
    await service.write_from_analysis(
        first,
        analysis(first, items=[item(act=SpeechAct.DECISION, due="2026-11-24")]),
    )
    old = (await facts(service))[0]

    second = make_session(day=20)
    await service.write_from_analysis(
        second,
        analysis(second, items=[item(act=SpeechAct.DECISION, due="2026-11-27")]),
    )

    retired = await service.get(old.id)
    assert retired.layer is MemoryLayer.ARCHIVE
    assert retired.retired_reason == RETIRED_SUPERSEDED
    assert retired.valid_to is not None
    assert retired.superseded_by is not None


async def test_a_corrected_memory_says_so(service: MemoryService) -> None:
    session = make_session()
    await service.write_from_analysis(session, analysis(session, items=[item()]))
    row = (await facts(service))[0]

    await service.correct(row.id, content="Pulkit committed to: Ship the deck v2")
    retired = await service.get(row.id)
    assert retired.layer is MemoryLayer.ARCHIVE
    assert retired.retired_reason == RETIRED_CORRECTED


async def test_resolving_a_conflict_archives_the_loser_and_promotes_the_keeper(
    service: MemoryService,
) -> None:
    """A person settling it is the strongest promotion evidence there is."""
    first = make_session(day=19)
    await service.write_from_analysis(
        first,
        analysis(first, items=[item(act=SpeechAct.DECISION, due="2026-11-24")]),
    )
    second = make_session(day=20)
    await service.write_from_analysis(
        second,
        analysis(second, items=[item(act=SpeechAct.DECISION, due="2026-11-27")]),
    )

    rows = await service.list_memories(user_id="manan", kind=MemoryKind.FACT)
    keeper = next(row for row in rows if row.conflicts_with)

    await service.resolve_conflict(keeper.id)

    settled = await service.get(keeper.id)
    assert settled.layer is MemoryLayer.LONG_TERM
    assert settled.promotion_basis == PROMOTED_USER_CONFIRMED
    assert settled.is_current
    assert settled.retired_reason == ""

    loser = next(
        row
        for row in await service.list_memories(user_id="manan", kind=MemoryKind.FACT)
        if row.id != keeper.id
    )
    assert loser.layer is MemoryLayer.ARCHIVE
    assert loser.retired_reason == RETIRED_RESOLVED


async def test_a_conflict_archives_the_old_row_and_keeps_the_link(
    service: MemoryService,
) -> None:
    """Both halves, and they are not in tension.

    The old row is archived, so it is no longer the answer to "when does the
    deck ship". It keeps its `conflicts_with` link, so the disagreement is
    still visible and a person can still settle it - which is what
    `resolve_conflict` then does, and why the keeper comes back out of the
    archive. Preserving a conflict never meant leaving two rows current.
    """
    first = make_session(day=19)
    await service.write_from_analysis(
        first,
        analysis(first, items=[item(act=SpeechAct.DECISION, due="2026-11-24")]),
    )
    second = make_session(day=20)
    await service.write_from_analysis(
        second,
        analysis(second, items=[item(act=SpeechAct.DECISION, due="2026-11-27")]),
    )

    rows = {row.attributes["due_date"]: row for row in await facts(service)}
    old, new_row = rows["2026-11-24"], rows["2026-11-27"]

    assert old.layer is MemoryLayer.ARCHIVE
    assert old.retired_reason == RETIRED_SUPERSEDED
    assert new_row.layer is MemoryLayer.SHORT_TERM
    assert new_row.is_current
    # The disagreement survives the archiving, in both directions.
    assert new_row.id in old.conflicts_with
    assert old.id in new_row.conflicts_with


async def test_adjudication_skips_what_the_terminal_route_settled(
    service: MemoryService,
) -> None:
    """An archived row is not awaiting a judgement; it has had one."""
    first = make_session(day=19)
    await service.write_from_analysis(
        first,
        analysis(first, items=[item(act=SpeechAct.DECISION, due="2026-11-24")]),
    )
    second = make_session(day=20)
    await service.write_from_analysis(
        second,
        analysis(second, items=[item(act=SpeechAct.DECISION, due="2026-11-27")]),
    )

    result = await service.adjudicate("manan")
    assert result.inconsistent == 0
    assert len(result.promoted) == 1
    promoted = await service.get(result.promoted[0])
    assert promoted.is_current


async def test_a_closed_but_unarchived_row_is_counted_not_promoted(
    service: MemoryService, repo
) -> None:
    """The canary. `_retire` cannot produce this; damage can.

    Written straight to the store, because no code path reaches it - which is
    the reason the guard exists at all.
    """
    session = make_session()
    await service.write_from_analysis(session, analysis(session, items=[item()]))
    row = (await facts(service))[0]
    row.source_session_ids = ["s1", "s2"]  # would otherwise promote
    row.valid_to = session.started_at + dt.timedelta(days=1)
    await repo.put(row)

    result = await service.adjudicate("manan")
    assert result.inconsistent == 1
    assert result.promoted == []
    assert (await service.get(row.id)).layer is MemoryLayer.SHORT_TERM


# --- lineage, end to end -------------------------------------------------------


async def test_search_returns_one_row_per_logical_fact(
    service: MemoryService,
) -> None:
    """A deadline moved twice used to fill three of twenty result slots."""
    for day, due in ((19, "2026-11-24"), (20, "2026-11-27"), (21, "2026-12-01")):
        session = make_session(day=day)
        await service.write_from_analysis(
            session,
            analysis(
                session, items=[item(act=SpeechAct.DECISION, due=due)]
            ),
        )

    all_versions = await service.list_memories(
        user_id="manan", kind=MemoryKind.FACT
    )
    assert len(all_versions) == 3

    hits = await service.search("deck", user_id="manan")
    assert len(hits) == 1
    assert hits[0].memory.is_current
    assert hits[0].memory.attributes["due_date"] == "2026-12-01"


async def test_a_match_on_an_old_version_answers_with_the_current_one(
    service: MemoryService,
) -> None:
    """Searching for the deadline that moved should find the fact that moved.

    The old wording is why it surfaced; the live row is the answer.
    """
    first = make_session(day=19)
    await service.write_from_analysis(
        first,
        analysis(
            first,
            items=[item("Ship the enclosure drawings", act=SpeechAct.DECISION, due="2026-11-24")],
        ),
    )
    second = make_session(day=20)
    await service.write_from_analysis(
        second,
        analysis(
            second,
            items=[
                item(
                    "Ship the enclosure drawings",
                    act=SpeechAct.DECISION,
                    due="2026-12-01",
                )
            ],
        ),
    )

    hits = await service.search("enclosure", user_id="manan")
    assert len(hits) == 1
    assert hits[0].memory.attributes["due_date"] == "2026-12-01"


async def test_current_version_follows_the_chain(service: MemoryService) -> None:
    """The chain has always been written; nothing followed it until now."""
    first = make_session(day=19)
    await service.write_from_analysis(
        first,
        analysis(first, items=[item(act=SpeechAct.DECISION, due="2026-11-24")]),
    )
    oldest = (await facts(service))[0]

    for day, due in ((20, "2026-11-27"), (21, "2026-12-01")):
        session = make_session(day=day)
        await service.write_from_analysis(
            session, analysis(session, items=[item(act=SpeechAct.DECISION, due=due)])
        )

    live = await service.current_version(oldest.id)
    assert live.id != oldest.id
    assert live.is_current
    assert live.attributes["due_date"] == "2026-12-01"


async def test_a_live_memory_is_its_own_current_version(
    service: MemoryService,
) -> None:
    session = make_session()
    await service.write_from_analysis(session, analysis(session, items=[item()]))
    row = (await facts(service))[0]
    assert (await service.current_version(row.id)).id == row.id
