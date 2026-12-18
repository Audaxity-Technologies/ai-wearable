"""Indexes propose, the ledger disposes. See docs/OMI_ADOPTION_PLAN.md §A9, §A10."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.models.graph import GraphEdge
from app.models.memory import Memory, MemoryKind, MemoryLayer
from app.repositories.json_repo import JsonRepository
from app.services.attribution import OwnerEvidence
from app.services.graph import GraphService
from app.services.memory import MemoryService

NOW = datetime(2026, 11, 19, 11, 30, tzinfo=UTC)


@pytest.fixture
def memories_repo(tmp_path) -> JsonRepository[Memory]:
    return JsonRepository(tmp_path / "memories.json", Memory)


@pytest.fixture
def edges_repo(tmp_path) -> JsonRepository[GraphEdge]:
    return JsonRepository(tmp_path / "edges.json", GraphEdge)


@pytest.fixture
def graph(edges_repo, memories_repo) -> GraphService:
    return GraphService(edges=edges_repo, memories=memories_repo)


@pytest.fixture
def memory(memories_repo, graph) -> MemoryService:
    return MemoryService(memories=memories_repo, graph=graph)


def a_fact(title: str = "send the compliance forms") -> Memory:
    return Memory(
        user_id="manan",
        kind=MemoryKind.FACT,
        key=f"fact:investor pitch:{title}",
        name=title,
        content=f"Pulkit committed to: {title}",
        subject="investor pitch",
        owner_evidence=OwnerEvidence.NAMED.value,
        attributes={"owner": "Pulkit", "project": "investor pitch"},
        source_session_ids=["session-1"],
        first_seen=NOW,
        last_seen=NOW,
    )


# --- A9: a stale projection must not be believed -----------------------------


async def test_an_archived_memory_stops_asserting_its_edges(
    graph: GraphService, memories_repo
) -> None:
    """The hazard item 9 introduced, and the rule that catches it.

    `rebuild` drops these eventually. Between writes the edge is still there,
    so without hydration the page shows a neighbour the ledger has retired.
    """
    row = a_fact()
    await memories_repo.put(row)
    await graph.record_for("manan", [row])
    assert (await graph.entity_page("manan", "person:pulkit")).related

    row.layer = MemoryLayer.ARCHIVE
    await memories_repo.put(row)

    # No rebuild. The read path alone must be correct.
    assert (await graph.entity_page("manan", "person:pulkit")).related == []
    assert (await graph.traverse("manan", "person:pulkit")).triples == []


async def test_an_edge_survives_while_any_asserting_memory_is_live(
    graph: GraphService, memories_repo
) -> None:
    """Hydration drops stale edges, not shared ones."""
    first, second = a_fact("send the forms"), a_fact("book the venue")
    for row in (first, second):
        await memories_repo.put(row)
    await graph.record_for("manan", [first, second])

    first.layer = MemoryLayer.ARCHIVE
    await memories_repo.put(first)

    page = await graph.entity_page("manan", "project:investor pitch")
    assert any(r.key == "person:pulkit" for r in page.related)


async def test_a_deleted_memory_cannot_be_resurrected_by_a_stale_edge(
    graph: GraphService, memories_repo
) -> None:
    """A10 by construction rather than by cleanup: whatever happened to the
    projection, a memory the ledger no longer holds asserts nothing."""
    row = a_fact()
    await memories_repo.put(row)
    await graph.record_for("manan", [row])

    await memories_repo.delete(row.id)

    assert (await graph.traverse("manan", "person:pulkit")).triples == []


async def test_without_a_ledger_the_edges_are_all_we_have(
    edges_repo, memories_repo
) -> None:
    """Filtering against a ledger we do not have would hide everything."""
    row = a_fact()
    await memories_repo.put(row)
    with_ledger = GraphService(edges=edges_repo, memories=memories_repo)
    await with_ledger.record_for("manan", [row])

    without = GraphService(edges=edges_repo)
    assert (await without.traverse("manan", "person:pulkit")).triples


# --- A9 in search ------------------------------------------------------------


async def test_a_fact_retired_with_no_successor_leaves_search(
    memory: MemoryService, memories_repo
) -> None:
    """`resolved_against` has nothing to resolve *to*, so the lineage collapse
    cannot catch it. Answering with the retired row would present a settled
    question as an open one."""
    row = a_fact("order the widget")
    await memories_repo.put(row)
    assert await memory.search("widget", user_id="manan")

    row.layer = MemoryLayer.ARCHIVE
    row.retired_reason = "resolved_against"
    await memories_repo.put(row)

    assert await memory.search("widget", user_id="manan") == []


async def test_a_superseded_match_still_answers_with_the_live_version(
    memory: MemoryService, memories_repo
) -> None:
    """The documented good behaviour, which the new filter must not break:
    someone searching "Friday" for a deadline that has since moved is looking
    for exactly this fact."""
    old = a_fact("ship on friday")
    new = a_fact("ship on monday")
    old.layer = MemoryLayer.ARCHIVE
    old.superseded_by = new.id
    old.retired_reason = "superseded"
    for row in (old, new):
        await memories_repo.put(row)

    hits = await memory.search("friday", user_id="manan")
    assert len(hits) == 1
    assert hits[0].memory.id == new.id
    assert hits[0].memory.layer is not MemoryLayer.ARCHIVE


# --- A10: the tombstone is committed first -----------------------------------


async def test_the_rejection_is_written_before_the_memory_is_removed(
    memories_repo, edges_repo, tmp_path
) -> None:
    """Ordering is the whole guarantee. A crash after the tombstone leaves
    the fact suppressed; a crash before it would let the fact come back."""
    from app.models.memory import Rejection
    from app.services.rejections import RejectionService

    order: list[str] = []

    class WatchedRejections(RejectionService):
        async def record(self, memory):  # type: ignore[override]
            order.append("tombstone")
            return await super().record(memory)

    class WatchedMemories(JsonRepository):
        async def delete(self, record_id: str) -> bool:
            order.append("cleanup")
            return await super().delete(record_id)

    repo = WatchedMemories(tmp_path / "m2.json", Memory)
    rejections = WatchedRejections(
        rejections=JsonRepository(tmp_path / "r.json", Rejection)
    )
    service = MemoryService(memories=repo, rejections=rejections)

    row = a_fact()
    await repo.put(row)
    await service.delete(row.id)

    assert order == ["tombstone", "cleanup"]


async def test_deleting_a_memory_clears_the_keys_it_left_behind(
    memory: MemoryService, graph: GraphService, memories_repo, edges_repo
) -> None:
    """Hygiene: a key like "fact:investor pitch:send the forms" is itself
    content, so it should not sit in the store after the user asked to be rid
    of it. Serving is already safe; this is about what remains at rest."""
    row = a_fact()
    await memories_repo.put(row)
    await graph.record_for("manan", [row])
    assert await edges_repo.list(user_id="manan")

    await memory.delete(row.id, remember_as_example=False)

    assert await edges_repo.list(user_id="manan") == []


async def test_a_shared_edge_keeps_its_other_citations(
    memory: MemoryService, graph: GraphService, memories_repo, edges_repo
) -> None:
    first, second = a_fact("send the forms"), a_fact("book the venue")
    for row in (first, second):
        await memories_repo.put(row)
    await graph.record_for("manan", [first, second])

    await memory.delete(first.id, remember_as_example=False)

    works = [
        e for e in await edges_repo.list(user_id="manan")
        if e.predicate == "works_on"
    ]
    assert len(works) == 1
    assert works[0].memory_ids == [second.id]
