"""Deriving, storing and reading the entity graph.

Three jobs, kept apart on purpose:

- `derive` turns an already-written set of memories into typed `EdgePlan`s. A
  pure function: no repository, no clock, no I/O. Every rule it applies reads
  a field that was validated before it got here.
- `GraphService.record` turns plans into rows, merging citations into the
  edge that already exists.
- `traverse` / `entity_page` read, inside `core/traversal`'s bounds.

**On atomicity.** Omi writes graph documents "atomically with the promoted
memory, never by a separate enrichment job". We keep the second half exactly -
edges are derived in the same call that wrote the memories, from those
memories - but we cannot honestly claim the first: the JSON repository has a
lock per file and no cross-file transaction, so a crash between the two
writes leaves the ledger ahead of the graph.

That is survivable here for a reason worth stating: **the graph is a
projection, not a source.** Every edge is derived from fields still sitting
on the memory rows, so `rebuild` can reconstruct the whole thing from the
ledger. Nothing is lost by a torn write except freshness, and nothing in the
graph is the only copy of anything.
"""

from __future__ import annotations

import logging

from app.core.logging import log_event
from app.core.time_utils import utc_now
from app.core.traversal import (
    MAX_EDGES_PER_NODE,
    MAX_HOPS,
    MAX_TRIPLES,
    Step,
    walk,
)
from app.models.analysis import OWNER_GROUP, OWNER_SELF, OWNER_UNKNOWN
from app.models.graph import (
    EdgePlan,
    EntityPage,
    GraphEdge,
    Predicate,
    RelatedItem,
    Triple,
    TraversalResult,
)
from app.models.memory import Memory, MemoryKind, MemoryLayer
from app.repositories.base import Repository
from app.services.attribution import OwnerEvidence

logger = logging.getLogger(__name__)

#: Omi's entity-page caps.
MAX_RELATED = 30
MAX_FACTS = 20

#: Owners that name no one in particular. `OWNER_SELF` is excluded too: the
#: owner string is resolved to a real person elsewhere, and "self" is a
#: pronoun, not a node.
NON_PERSONS = frozenset({OWNER_UNKNOWN, OWNER_GROUP, OWNER_SELF})


def person_key(name: str) -> str:
    """The node a person's name denotes.

    Built the same way `MemoryService` builds `person:` keys, because the two
    have to agree: an edge pointing at a key no memory uses is an edge that
    leads nowhere.
    """
    from app.core.text import normalise

    return f"person:{normalise(name)}"


def derive(memories: list[Memory]) -> list[EdgePlan]:
    """The graph implied by these memory rows.

    Pure. Every plan here restates something already stored and already
    checked - a project name, an owner with evidence, who was speaking - so
    no model output is read and no sentence is believed.
    """
    plans: dict[str, EdgePlan] = {}

    def add(subject: str, predicate: Predicate, obj: str, memory: Memory) -> None:
        if not subject or not obj or subject == obj:
            return
        plan = EdgePlan(
            subject_key=subject,
            predicate=predicate,
            object_key=obj,
            memory_ids=(memory.id,),
            session_ids=tuple(memory.source_session_ids),
        )
        existing = plans.get(plan.edge_key)
        if existing is None:
            plans[plan.edge_key] = plan
            return
        # Two memories asserting the same relation: both are citations.
        plans[plan.edge_key] = existing.model_copy(
            update={
                "memory_ids": tuple(
                    dict.fromkeys(existing.memory_ids + plan.memory_ids)
                ),
                "session_ids": tuple(
                    dict.fromkeys(existing.session_ids + plan.session_ids)
                ),
            }
        )

    for memory in memories:
        if memory.kind is not MemoryKind.FACT:
            continue

        project = (memory.attributes.get("project") or "").strip()
        project_node = f"project:{_normalise(project)}" if project else ""
        if project_node:
            add(memory.key, Predicate.ABOUT, project_node, memory)

        owner = (memory.attributes.get("owner") or "").strip()
        evidence = _evidence(memory.owner_evidence)
        # The attribution gate, inherited whole from item 8. An owner we
        # guessed is not allowed to become a citable triple, which is the
        # whole point of making triples citable.
        owns = bool(owner) and owner not in NON_PERSONS and evidence.is_attributed
        if owns:
            owner_node = person_key(owner)
            add(memory.key, Predicate.OWNED_BY, owner_node, memory)
            if project_node:
                add(owner_node, Predicate.WORKS_ON, project_node, memory)

    # Who spoke with whom, from the person rows of one conversation. Stored
    # once in sorted order because `spoke_with` is symmetric; the walk reads
    # edges in both directions.
    speakers = sorted(
        {
            memory.key: memory
            for memory in memories
            if memory.kind is MemoryKind.PERSON
            and memory.attributes.get("speaking") == "true"
        }.values(),
        key=lambda m: m.key,
    )
    for i, first in enumerate(speakers):
        for second in speakers[i + 1 :]:
            add(first.key, Predicate.SPOKE_WITH, second.key, first)

    return list(plans.values())


def _normalise(text: str) -> str:
    from app.core.text import normalise

    return normalise(text)


def _evidence(raw: str) -> OwnerEvidence:
    try:
        return OwnerEvidence(raw)
    except ValueError:
        # An unknown evidence string is not evidence.
        return OwnerEvidence.UNKNOWN


class GraphService:
    def __init__(
        self,
        *,
        edges: Repository[GraphEdge],
        memories: Repository[Memory] | None = None,
    ) -> None:
        self._edges = edges
        self._memories = memories

    # --- writing ---------------------------------------------------------

    async def record(
        self, user_id: str, plans: list[EdgePlan]
    ) -> list[GraphEdge]:
        """Merge plans into stored edges. The only writer."""
        if not plans:
            return []

        stored = {
            edge.edge_key: edge
            for edge in await self._edges.list(user_id=user_id)
        }
        written: list[GraphEdge] = []
        now = utc_now()

        for plan in plans:
            edge = stored.get(plan.edge_key)
            if edge is None:
                edge = GraphEdge(
                    user_id=user_id,
                    subject_key=plan.subject_key,
                    predicate=plan.predicate.value,
                    object_key=plan.object_key,
                    edge_key=plan.edge_key,
                    memory_ids=list(plan.memory_ids),
                    session_ids=list(plan.session_ids),
                    mention_count=1,
                    first_seen=now,
                    last_seen=now,
                )
            else:
                before = len(edge.memory_ids)
                edge.memory_ids = list(
                    dict.fromkeys(edge.memory_ids + list(plan.memory_ids))
                )
                edge.session_ids = list(
                    dict.fromkeys(edge.session_ids + list(plan.session_ids))
                )
                # Counted per assertion, not per write: re-running the same
                # analysis must not inflate it.
                if len(edge.memory_ids) > before:
                    edge.mention_count += 1
                edge.last_seen = now
                edge.touch()

            await self._edges.put(edge)
            stored[edge.edge_key] = edge
            written.append(edge)

        log_event(
            logger,
            "graph.written",
            user_id=user_id,
            edges=len(written),
        )
        return written

    async def record_for(
        self, user_id: str, memories: list[Memory]
    ) -> list[GraphEdge]:
        """Derive and store in one step, for the memory writer to call."""
        return await self.record(user_id, derive(memories))

    async def forget_memory(self, user_id: str, memory_id: str) -> int:
        """Drop a deleted memory's citations, and any edge left uncited.

        Hygiene rather than correctness: `_live_memory_ids` already stops a
        deleted memory's edges being served. This stops the key itself - which
        carries the title - sitting in the store after the user asked for the
        content to be gone.
        """
        removed = 0
        for edge in await self._edges.list(user_id=user_id):
            if memory_id not in edge.memory_ids:
                continue
            edge.memory_ids = [m for m in edge.memory_ids if m != memory_id]
            if not edge.memory_ids:
                await self._edges.delete(edge.id)
                removed += 1
            else:
                edge.touch()
                await self._edges.put(edge)
        return removed

    async def rebuild(self, user_id: str) -> int:
        """Reconstruct every edge from the ledger.

        The repair for a torn write, and the reason one is tolerable. Edges
        no longer implied by any memory are deleted, so this also cleans up
        after a memory that was retired or corrected.
        """
        if self._memories is None:  # pragma: no cover - wiring guard
            return 0

        memories = await self._memories.list(user_id=user_id)
        live = [m for m in memories if m.layer is not MemoryLayer.ARCHIVE]
        plans = {plan.edge_key for plan in derive(live)}

        for edge in await self._edges.list(user_id=user_id):
            if edge.edge_key not in plans:
                await self._edges.delete(edge.id)

        written = await self.record(user_id, derive(live))
        log_event(logger, "graph.rebuilt", user_id=user_id, edges=len(written))
        return len(written)

    # --- reading ---------------------------------------------------------

    async def _live_memory_ids(self, user_id: str) -> set[str] | None:
        """Ids the ledger will still vouch for.

        A9, applied where it bites: an index is a set of candidates, and the
        repository decides. Without this an archived or deleted memory keeps
        asserting its edges until `rebuild` happens to run - the projection
        lags and the reader trusts it. Hydrating on read makes the lag
        invisible instead of wrong, and it is also what makes a deletion
        unresurrectable: no live memory, no edge, whatever the cleanup did.

        `None` means we have no ledger to check against, in which case the
        stored edges are all we have and filtering would hide everything.
        """
        if self._memories is None:
            return None
        return {
            memory.id
            for memory in await self._memories.list(user_id=user_id)
            if memory.layer is not MemoryLayer.ARCHIVE
        }

    async def _adjacency(self, user_id: str) -> dict[str, list[Step]]:
        """Both directions, so an edge can be read from either end."""
        table: dict[str, list[Step]] = {}
        live = await self._live_memory_ids(user_id)
        for edge in await self._edges.list(user_id=user_id):
            if not edge.cited:
                # An uncited edge is a bug, not a fact. Never served.
                continue
            if live is not None and not (set(edge.memory_ids) & live):
                # Every memory that asserted this is archived or gone. The
                # edge is stale; the ledger has the last word.
                continue
            step = Step(
                edge.subject_key, edge.predicate, edge.object_key, edge.object_key
            )
            table.setdefault(edge.subject_key, []).append(step)
            table.setdefault(edge.object_key, []).append(
                Step(
                    edge.subject_key,
                    edge.predicate,
                    edge.object_key,
                    edge.subject_key,
                )
            )
        return table

    async def traverse(
        self,
        user_id: str,
        start: str,
        *,
        max_hops: int = MAX_HOPS,
        max_edges_per_node: int = MAX_EDGES_PER_NODE,
        max_triples: int = MAX_TRIPLES,
    ) -> TraversalResult:
        table = await self._adjacency(user_id)
        live = await self._live_memory_ids(user_id)
        citations = {
            edge.edge_key: edge
            for edge in await self._edges.list(user_id=user_id)
            if live is None or set(edge.memory_ids) & live
        }

        found = walk(
            start,
            lambda node: table.get(node, []),
            max_hops=max_hops,
            max_edges_per_node=max_edges_per_node,
            max_triples=max_triples,
        )

        triples: list[Triple] = []
        for step in found.steps:
            edge = citations.get(
                f"{step.subject}|{step.predicate}|{step.object}"
            )
            triples.append(
                Triple(
                    subject=step.subject,
                    predicate=step.predicate,
                    object=step.object,
                    memory_ids=list(edge.memory_ids) if edge else [],
                    session_ids=list(edge.session_ids) if edge else [],
                    mention_count=edge.mention_count if edge else 1,
                )
            )

        return TraversalResult(
            start=start,
            triples=triples,
            nodes=found.nodes,
            hops=found.hops,
            fanout_truncated=found.fanout_truncated,
            budget_exhausted=found.budget_exhausted,
        )

    async def entity_page(self, user_id: str, key: str) -> EntityPage:
        """What we know about one entity, with its receipts.

        One hop, not two: a page answers "what is attached to this", and a
        second hop brings in things attached to the neighbours, which reads
        as noise on a page even when it is useful in a prompt.
        """
        result = await self.traverse(user_id, key, max_hops=1)

        rows: dict[str, Memory] = {}
        if self._memories is not None:
            for memory in await self._memories.list(user_id=user_id):
                rows[memory.key] = memory

        subject = rows.get(key)
        related: list[RelatedItem] = []
        sessions: list[str] = []

        for triple in result.triples:
            other = triple.object if triple.subject == key else triple.subject
            neighbour = rows.get(other)
            related.append(
                RelatedItem(
                    key=other,
                    predicate=triple.predicate,
                    name=neighbour.name if neighbour else "",
                    content=neighbour.content if neighbour else "",
                    layer=neighbour.layer.value if neighbour else "",
                    session_ids=triple.session_ids,
                )
            )
            sessions.extend(triple.session_ids)

        truncated = result.truncated or len(related) > MAX_RELATED
        related = related[:MAX_RELATED]

        facts = [
            row.content
            for row in sorted(
                (
                    row
                    for row in rows.values()
                    if row.subject
                    and row.kind is MemoryKind.FACT
                    and _normalise(row.subject) == _normalise(_name_of(key))
                ),
                key=lambda r: r.last_seen or r.created_at,
                reverse=True,
            )
        ][:MAX_FACTS]

        return EntityPage(
            key=key,
            kind=subject.kind.value if subject else _kind_of(key),
            name=subject.name if subject else _name_of(key),
            related=related,
            facts=facts,
            session_ids=list(dict.fromkeys(sessions)),
            edge_count=len(result.triples),
            truncated=truncated,
        )


def _kind_of(key: str) -> str:
    return key.split(":", 1)[0] if ":" in key else ""


def _name_of(key: str) -> str:
    return key.split(":", 1)[1] if ":" in key else key
