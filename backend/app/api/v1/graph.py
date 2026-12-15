"""Entity pages and bounded traversal.

Read-only. The graph is written by `MemoryService` as facts are recorded;
there is no endpoint that asserts a triple, because a triple nobody can trace
to a conversation is the thing this design refuses.
"""

from __future__ import annotations

from fastapi import APIRouter, Query

from app.api.deps import CurrentUserId, GraphServiceDep
from app.core.traversal import MAX_HOPS
from app.models.graph import EntityPage, TraversalResult

router = APIRouter(prefix="/graph", tags=["graph"])


@router.get(
    "/entity",
    response_model=EntityPage,
    summary="What we know about one entity, with its receipts",
)
async def entity_page(
    service: GraphServiceDep,
    user_id: CurrentUserId,
    key: str = Query(
        ...,
        description=(
            "A memory key: person:manan, project:investor pitch, "
            "fact:investor pitch:send the forms"
        ),
    ),
) -> EntityPage:
    """One hop out from the entity. Keys are passed as a query parameter
    because they contain colons and spaces."""
    return await service.entity_page(user_id, key)


@router.get(
    "/traverse",
    response_model=TraversalResult,
    summary="A bounded walk from one entity",
)
async def traverse(
    service: GraphServiceDep,
    user_id: CurrentUserId,
    key: str = Query(..., description="The node to start from."),
    hops: int = Query(MAX_HOPS, ge=0, le=MAX_HOPS),
) -> TraversalResult:
    """Bounded by `core/traversal`. The response reports whether it was
    truncated, so a caller can tell a complete answer from a partial one."""
    return await service.traverse(user_id, key, max_hops=hops)


@router.post(
    "/rebuild",
    summary="Reconstruct every edge from the memory ledger",
)
async def rebuild(
    service: GraphServiceDep,
    user_id: CurrentUserId,
) -> dict[str, int]:
    """The repair for a torn write. Safe to run at any time: the graph is a
    projection of the ledger, so this is a recomputation, not a migration."""
    return {"edges": await service.rebuild(user_id)}
