"""Derivation, citation and entity pages. See docs/OMI_ADOPTION_PLAN.md §A5."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.models.analysis import OWNER_GROUP, OWNER_SELF, OWNER_UNKNOWN
from app.models.graph import GraphEdge, Predicate, is_predicate
from app.models.memory import Memory, MemoryKind, MemoryLayer
from app.repositories.json_repo import JsonRepository
from app.services.attribution import OwnerEvidence
from app.services.graph import GraphService, derive, person_key

NOW = datetime(2026, 11, 19, 11, 30, tzinfo=UTC)


@pytest.fixture
def edges_repo(tmp_path) -> JsonRepository[GraphEdge]:
    return JsonRepository(tmp_path / "edges.json", GraphEdge)


@pytest.fixture
def memories_repo(tmp_path) -> JsonRepository[Memory]:
    return JsonRepository(tmp_path / "memories.json", Memory)


@pytest.fixture
def service(edges_repo, memories_repo) -> GraphService:
    return GraphService(edges=edges_repo, memories=memories_repo)


def fact(
    title: str = "send the compliance forms",
    *,
    project: str = "investor pitch",
    owner: str = "Pulkit",
    evidence: OwnerEvidence = OwnerEvidence.NAMED,
    session: str = "session-1",
) -> Memory:
    attributes = {"owner": owner} if owner else {}
    if project:
        attributes["project"] = project
    return Memory(
        user_id="manan",
        kind=MemoryKind.FACT,
        key=f"fact:{project}:{title}",
        name=title,
        content=f"{owner} committed to: {title}",
        subject=project or owner,
        owner_evidence=evidence.value,
        attributes=attributes,
        source_session_ids=[session],
        first_seen=NOW,
        last_seen=NOW,
    )


def person(name: str, *, speaking: bool = True, session: str = "session-1") -> Memory:
    return Memory(
        user_id="manan",
        kind=MemoryKind.PERSON,
        key=person_key(name),
        name=name,
        content=f"{name} took part in a conversation.",
        subject=name,
        attributes={"speaking": str(speaking).lower()},
        source_session_ids=[session],
        first_seen=NOW,
        last_seen=NOW,
    )


# --- the predicate rule ------------------------------------------------------


def test_every_predicate_matches_their_pattern() -> None:
    assert all(is_predicate(p.value) for p in Predicate)


def test_the_pattern_refuses_what_it_should() -> None:
    assert not is_predicate("Owned_By")
    assert not is_predicate("owned_")
    assert not is_predicate("1owner")
    assert not is_predicate("owned by")
    assert not is_predicate("")


# --- derivation is pure, and reads only checked fields -----------------------


def test_a_fact_is_about_its_project() -> None:
    plans = derive([fact()])
    about = [p for p in plans if p.predicate is Predicate.ABOUT]
    assert len(about) == 1
    assert about[0].object_key == "project:investor pitch"


def test_an_attributed_owner_becomes_an_edge() -> None:
    plans = derive([fact()])
    owned = [p for p in plans if p.predicate is Predicate.OWNED_BY]
    assert len(owned) == 1
    assert owned[0].object_key == "person:pulkit"


def test_a_guessed_owner_never_becomes_a_triple(
) -> None:
    """Item 8's gate, inherited whole.

    The point of making every triple citable is defeated if the citation is
    "a model thought so". An unresolved speaker is exactly that.
    """
    plans = derive([fact(evidence=OwnerEvidence.UNRESOLVED_SPEAKER)])
    assert not [p for p in plans if p.predicate is Predicate.OWNED_BY]
    # The project edge still stands: the project was not guessed.
    assert [p for p in plans if p.predicate is Predicate.ABOUT]


@pytest.mark.parametrize("owner", [OWNER_UNKNOWN, OWNER_GROUP, OWNER_SELF, ""])
def test_an_owner_who_names_nobody_is_not_a_node(owner: str) -> None:
    """"Self" is a pronoun, "everyone" is not a person, and unknown is an
    absence. None of the three is an entity."""
    plans = derive([fact(owner=owner)])
    assert not [p for p in plans if p.predicate is Predicate.OWNED_BY]


def test_an_unrecognised_evidence_string_is_not_evidence() -> None:
    memory = fact()
    memory.owner_evidence = "something_we_do_not_know"
    plans = derive([memory])
    assert not [p for p in plans if p.predicate is Predicate.OWNED_BY]


def test_owning_work_on_a_project_means_working_on_it() -> None:
    plans = derive([fact()])
    works = [p for p in plans if p.predicate is Predicate.WORKS_ON]
    assert len(works) == 1
    assert works[0].subject_key == "person:pulkit"
    assert works[0].object_key == "project:investor pitch"


def test_no_project_means_no_works_on() -> None:
    plans = derive([fact(project="")])
    assert not [p for p in plans if p.predicate is Predicate.WORKS_ON]


def test_two_speakers_spoke_with_each_other() -> None:
    plans = derive([person("Manan"), person("Pulkit")])
    spoke = [p for p in plans if p.predicate is Predicate.SPOKE_WITH]
    assert len(spoke) == 1
    # Stored once, in sorted order, because the relation is symmetric.
    assert spoke[0].subject_key == "person:manan"
    assert spoke[0].object_key == "person:pulkit"


def test_someone_merely_mentioned_did_not_speak() -> None:
    plans = derive([person("Manan"), person("Dinesh", speaking=False)])
    assert not [p for p in plans if p.predicate is Predicate.SPOKE_WITH]


def test_three_speakers_make_three_pairs() -> None:
    plans = derive([person("Manan"), person("Pulkit"), person("Dinesh")])
    assert len([p for p in plans if p.predicate is Predicate.SPOKE_WITH]) == 3


def test_a_sole_speaker_has_nobody_to_speak_with() -> None:
    assert not [
        p for p in derive([person("Manan")]) if p.predicate is Predicate.SPOKE_WITH
    ]


def test_every_plan_cites_a_memory() -> None:
    """An edge with no evidence is what this design exists to prevent."""
    plans = derive([fact(), person("Manan"), person("Pulkit")])
    assert plans
    assert all(p.memory_ids for p in plans)


def test_two_memories_asserting_one_relation_both_cite_it() -> None:
    first = fact("send the forms", session="session-1")
    second = fact("book the venue", session="session-2")
    plans = derive([first, second])
    works = next(p for p in plans if p.predicate is Predicate.WORKS_ON)
    assert set(works.memory_ids) == {first.id, second.id}
    assert set(works.session_ids) == {"session-1", "session-2"}


def test_derivation_ignores_everything_it_cannot_check() -> None:
    """A preference row carries no project, owner or speaking flag, so it
    implies nothing. No rule here reads prose."""
    row = Memory(
        user_id="manan",
        kind=MemoryKind.PREFERENCE,
        key="preference:tea",
        name="tea",
        content="Manan prefers tea, and said so about the investor pitch.",
    )
    assert derive([row]) == []


# --- storage and citation ----------------------------------------------------


async def test_recording_stores_one_row_per_relation(service: GraphService) -> None:
    written = await service.record_for("manan", [fact()])
    assert len(written) == 3  # about, owned_by, works_on
    assert all(edge.cited for edge in written)


async def test_re_asserting_merges_instead_of_duplicating(
    service: GraphService, edges_repo
) -> None:
    await service.record_for("manan", [fact("send the forms", session="session-1")])
    await service.record_for("manan", [fact("book the venue", session="session-2")])

    works = [
        e for e in await edges_repo.list(user_id="manan")
        if e.predicate == Predicate.WORKS_ON.value
    ]
    assert len(works) == 1
    assert len(works[0].memory_ids) == 2
    assert works[0].mention_count == 2
    assert set(works[0].session_ids) == {"session-1", "session-2"}


async def test_writing_the_same_analysis_twice_does_not_inflate_the_count(
    service: GraphService, edges_repo
) -> None:
    """Re-processing a conversation must not look like it happened twice."""
    row = fact()
    await service.record_for("manan", [row])
    await service.record_for("manan", [row])

    works = [
        e for e in await edges_repo.list(user_id="manan")
        if e.predicate == Predicate.WORKS_ON.value
    ]
    assert len(works) == 1
    assert works[0].mention_count == 1


async def test_recording_nothing_writes_nothing(service: GraphService, edges_repo) -> None:
    assert await service.record("manan", []) == []
    assert await edges_repo.list(user_id="manan") == []


# --- reading -----------------------------------------------------------------


async def test_a_walk_returns_the_citations(
    service: GraphService, memories_repo
) -> None:
    row = fact()
    # Stored first, as a real caller does: since §A9 the read path hydrates
    # against the ledger, so an edge whose memory the ledger does not hold is
    # correctly not served. See `tests/test_projections.py`.
    await memories_repo.put(row)
    await service.record_for("manan", [row])

    result = await service.traverse("manan", "person:pulkit")
    assert result.triples
    assert all(t.memory_ids for t in result.triples)
    assert any(row.id in t.memory_ids for t in result.triples)


async def test_an_uncited_edge_is_never_served(
    service: GraphService, edges_repo
) -> None:
    """A bug, not a fact. Written straight to the store, since no code path
    produces one."""
    await edges_repo.put(
        GraphEdge(
            user_id="manan",
            subject_key="person:manan",
            predicate="spoke_with",
            object_key="person:ghost",
            edge_key="person:manan|spoke_with|person:ghost",
        )
    )
    result = await service.traverse("manan", "person:manan")
    assert result.triples == []


async def test_a_persons_page_shows_what_they_own(
    service: GraphService, memories_repo
) -> None:
    row = fact()
    await memories_repo.put(row)
    await service.record_for("manan", [row])

    page = await service.entity_page("manan", "person:pulkit")
    predicates = {r.predicate for r in page.related}
    assert "owned_by" in predicates
    assert "works_on" in predicates
    assert page.kind == "person"


async def test_a_projects_page_names_its_people(
    service: GraphService, memories_repo
) -> None:
    row = fact()
    await memories_repo.put(row)
    await service.record_for("manan", [row])

    page = await service.entity_page("manan", "project:investor pitch")
    assert any(r.key == "person:pulkit" for r in page.related)
    assert page.session_ids == ["session-1"]


async def test_a_page_for_an_entity_we_have_never_heard_of_is_empty(
    service: GraphService,
) -> None:
    page = await service.entity_page("manan", "person:nobody")
    assert page.related == []
    assert page.facts == []
    assert page.kind == "person"
    assert page.name == "nobody"


async def test_one_users_graph_is_not_anothers(
    service: GraphService, memories_repo
) -> None:
    row = fact()
    await memories_repo.put(row)
    await service.record_for("manan", [row])

    assert (await service.traverse("pulkit", "person:pulkit")).triples == []


# --- the projection property --------------------------------------------------


async def test_rebuilding_reconstructs_the_whole_graph(
    service: GraphService, memories_repo, edges_repo
) -> None:
    """The reason a torn write is survivable: nothing here is the only copy
    of anything."""
    row = fact()
    await memories_repo.put(row)
    await service.record_for("manan", [row])
    before = {e.edge_key for e in await edges_repo.list(user_id="manan")}

    for edge in await edges_repo.list(user_id="manan"):
        await edges_repo.delete(edge.id)
    assert await edges_repo.list(user_id="manan") == []

    await service.rebuild("manan")
    assert {e.edge_key for e in await edges_repo.list(user_id="manan")} == before


async def test_rebuilding_drops_edges_the_ledger_no_longer_implies(
    service: GraphService, memories_repo, edges_repo
) -> None:
    """An archived memory stops asserting its edges."""
    row = fact()
    await memories_repo.put(row)
    await service.record_for("manan", [row])
    assert await edges_repo.list(user_id="manan")

    row.layer = MemoryLayer.ARCHIVE
    await memories_repo.put(row)

    await service.rebuild("manan")
    assert await edges_repo.list(user_id="manan") == []


# --- written with the fact, not by a later job -------------------------------


async def test_recording_a_conversation_writes_its_edges(tmp_path) -> None:
    """The half of Omi's atomicity claim we can honour: same call, same
    validated input, no separate enrichment pass."""
    from app.models.analysis import (
        AnalysisItem,
        ConversationAnalysis,
        DateResolution,
        DueDate,
        Participant,
        SpeechAct,
    )
    from app.models.domain import Session
    from app.services.memory import MemoryService

    memories_repo: JsonRepository[Memory] = JsonRepository(
        tmp_path / "m.json", Memory
    )
    edges_repo: JsonRepository[GraphEdge] = JsonRepository(
        tmp_path / "e.json", GraphEdge
    )
    graph = GraphService(edges=edges_repo, memories=memories_repo)
    memory = MemoryService(memories=memories_repo, graph=graph)

    session = Session(
        user_id="manan",
        tz="Asia/Kolkata",
        started_at=NOW,
        transcript="...",
    )
    analysis = ConversationAnalysis(
        id=session.id,
        session_id=session.id,
        participants=[
            Participant(name="Manan", speaking=True),
            Participant(name="Pulkit", speaking=True),
        ],
        projects=["Investor pitch"],
        items=[
            AnalysisItem(
                title="Send the compliance forms",
                act=SpeechAct.COMMITMENT,
                owner="Pulkit",
                project="Investor pitch",
                source_quote="I'll send the compliance forms.",
                confidence=0.9,
                due=DueDate(resolution=DateResolution.NONE),
            )
        ],
    )

    await memory.write_from_analysis(session, analysis)

    stored = await edges_repo.list(user_id="manan")
    assert stored, "edges should be written with the facts"
    assert all(edge.cited for edge in stored)
    assert {e.predicate for e in stored} >= {"about", "spoke_with"}


async def test_a_graph_failure_does_not_lose_the_memory(tmp_path) -> None:
    """A projection is not worth losing a commitment over."""
    from app.models.analysis import ConversationAnalysis, Participant
    from app.models.domain import Session
    from app.services.memory import MemoryService

    class Exploding(GraphService):
        async def record_for(self, user_id, memories):  # type: ignore[override]
            raise RuntimeError("graph is down")

    memories_repo: JsonRepository[Memory] = JsonRepository(
        tmp_path / "m.json", Memory
    )
    edges_repo: JsonRepository[GraphEdge] = JsonRepository(
        tmp_path / "e.json", GraphEdge
    )
    memory = MemoryService(
        memories=memories_repo,
        graph=Exploding(edges=edges_repo, memories=memories_repo),
    )

    session = Session(
        user_id="manan", tz="Asia/Kolkata", started_at=NOW, transcript="..."
    )
    result = await memory.write_from_analysis(
        session,
        ConversationAnalysis(
            id=session.id,
            session_id=session.id,
            participants=[Participant(name="Manan", speaking=True)],
        ),
    )

    assert result.created
    assert await memories_repo.list(user_id="manan")
