"""Memory routes: browse, search, inspect conflicts, correct, delete."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response, status

from app.api.deps import (
    CurrentUserId,
    MemoryServiceDep,
    RejectionServiceDep,
)
from app.core.errors import NotFoundError
from app.models.dto import (
    MemoryChange,
    MemoryCorrection,
    MemoryList,
    MemoryResponse,
    MemorySearchResponse,
    RejectionList,
    RejectionResponse,
)
from app.models.memory import AdjudicationResult, MemoryKind

router = APIRouter(prefix="/memory", tags=["memory"])


@router.get("", response_model=MemoryList, summary="Browse memories")
async def list_memories(
    service: MemoryServiceDep,
    user_id: CurrentUserId,
    kind: Annotated[MemoryKind | None, Query()] = None,
    project: Annotated[str | None, Query()] = None,
    conflicts_only: Annotated[
        bool, Query(description="Only memories that contradict another")
    ] = False,
) -> MemoryList:
    memories = await service.list_memories(
        user_id=user_id,
        kind=kind,
        project=project,
        conflicts_only=conflicts_only,
    )
    return MemoryList(
        memories=[MemoryResponse.from_domain(item) for item in memories],
        total=len(memories),
    )


@router.get(
    "/search",
    response_model=MemorySearchResponse,
    summary="Keyword search across names, content and source quotes",
)
async def search_memories(
    service: MemoryServiceDep,
    user_id: CurrentUserId,
    q: Annotated[str, Query(min_length=1, description="Search terms")],
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> MemorySearchResponse:
    hits = await service.search(q, user_id=user_id, limit=limit)
    return MemorySearchResponse(
        query=q,
        results=[
            MemoryResponse.from_domain(
                hit.memory, score=hit.score, matched_terms=hit.matched_terms
            )
            for hit in hits
        ],
        total=len(hits),
    )


# --- bi-temporal reads (phase E) ------------------------------------------


@router.get(
    "/as-of",
    response_model=MemoryList,
    summary="What was believed true at a moment in the past",
)
async def memories_as_of(
    service: MemoryServiceDep,
    user_id: CurrentUserId,
    when: Annotated[datetime, Query(description="ISO-8601 with an offset")],
) -> MemoryList:
    """The question `conflicts_with` could never answer.

    "What did we think the deadline was in February" needs the version whose
    validity interval contained February, not the version that survived.
    """
    rows = await service.as_of(user_id=user_id, when=when)
    return MemoryList(
        memories=[MemoryResponse.from_domain(row) for row in rows],
        total=len(rows),
    )


@router.get(
    "/changes",
    response_model=list[MemoryChange],
    summary="Facts that keep moving, most-revised first",
)
async def changed_memories(
    service: MemoryServiceDep, user_id: CurrentUserId
) -> list[MemoryChange]:
    """What a weekly review is built on.

    The things that keep changing are the things worth looking at, and
    nothing else in the product surfaces them.
    """
    changes = await service.changed_facts(user_id=user_id)
    out: list[MemoryChange] = []
    for key, count in changes:
        versions = await service.history(user_id=user_id, key=key)
        out.append(
            MemoryChange(
                key=key,
                name=versions[-1].name if versions else key,
                change_count=count,
                current=(
                    MemoryResponse.from_domain(versions[-1])
                    if versions
                    else None
                ),
            )
        )
    return out


@router.get(
    "/history",
    response_model=MemoryList,
    summary="Every version of one fact, oldest first",
)
async def memory_history(
    service: MemoryServiceDep,
    user_id: CurrentUserId,
    key: Annotated[str, Query(description="The memory's dedupe key")],
) -> MemoryList:
    """Matched on `key` rather than by walking `superseded_by`: a chain can
    be broken by a hand-deleted row, and the key survives that."""
    rows = await service.history(user_id=user_id, key=key)
    return MemoryList(
        memories=[MemoryResponse.from_domain(row) for row in rows],
        total=len(rows),
    )


@router.get(
    "/rejections",
    response_model=RejectionList,
    summary="Facts you deleted, and which of them extraction still sees",
)
async def list_rejections(
    service: RejectionServiceDep,
    user_id: CurrentUserId,
) -> RejectionList:
    """Declared before `/{memory_id}`, or that route would swallow it.

    `in_use` is the honest part: every rejection is kept, but only the newest
    handful inside the age and character budget reach a prompt. Showing the
    whole list without saying which ones are active would imply the system is
    still being taught by a correction it has aged out of.
    """
    rows = await service.list_for(user_id)
    active = await service.active_ids(user_id)
    responses = [
        RejectionResponse.from_domain(row, in_use=row.id in active)
        for row in rows
    ]
    return RejectionList(
        rejections=responses,
        total=len(responses),
        in_use=sum(1 for row in responses if row.in_use),
    )


@router.post(
    "/adjudicate",
    response_model=AdjudicationResult,
    summary="Decide what the short-term layer has been holding",
)
async def adjudicate(
    service: MemoryServiceDep,
    user_id: CurrentUserId,
) -> AdjudicationResult:
    """Promote what the rules justify; hold the rest, and count what is overdue.

    Nothing here deletes, hides or demotes a memory. Declared before
    `/{memory_id}` so the path is not read as a memory id.
    """
    return await service.adjudicate(user_id)


async def _own_memory(
    memory_id: str, service: MemoryServiceDep, user_id: CurrentUserId
) -> str:
    """The id, if it is this user's. Somebody else's is simply not found."""
    if (await service.get(memory_id)).user_id != user_id:
        raise NotFoundError(f"Memory not found: {memory_id}")
    return memory_id


OwnMemory = Annotated[str, Depends(_own_memory)]


@router.get("/{memory_id}", response_model=MemoryResponse)
async def get_memory(
    memory_id: OwnMemory, service: MemoryServiceDep
) -> MemoryResponse:
    return MemoryResponse.from_domain(await service.get(memory_id))


@router.delete(
    "/{memory_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a memory (user correction)",
)
async def delete_memory(
    memory_id: OwnMemory,
    service: MemoryServiceDep,
    feedback: Annotated[
        bool,
        Query(
            description=(
                "Keep the wording as a negative example for future "
                "extraction. Pass false when deleting because the content "
                "should not exist anywhere."
            )
        ),
    ] = True,
) -> Response:
    await service.delete(memory_id, remember_as_example=feedback)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{memory_id}/resolve",
    response_model=MemoryResponse,
    summary="Settle a contradiction: this version is the right one",
)
async def resolve_conflict(
    memory_id: OwnMemory, service: MemoryServiceDep
) -> MemoryResponse:
    """Keep this version and close the ones it contradicts.

    Nothing is deleted, so "what did we believe in February" still answers
    correctly. The difference from an automatic supersede is that a person
    decided, and the rows say so.
    """
    return MemoryResponse.from_domain(await service.resolve_conflict(memory_id))


@router.post(
    "/{memory_id}/correct",
    response_model=MemoryResponse,
    summary="Rewrite a fact that was recorded wrongly",
)
async def correct_memory(
    memory_id: OwnMemory, body: MemoryCorrection, service: MemoryServiceDep
) -> MemoryResponse:
    """Write a corrected version, keeping the original as history.

    Returns the new version. The original stays readable and is marked as
    replaced, because an app that can silently rewrite its own past is one
    you cannot check.
    """
    return MemoryResponse.from_domain(
        await service.correct(memory_id, content=body.content, name=body.name)
    )
