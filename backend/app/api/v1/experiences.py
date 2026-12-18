"""Experiences: what you decided, what came of it, what you learnt.

Read-mostly. The consolidation pass writes them as *proposed*; the person
confirms or rejects. Rejecting retires the record rather than deleting it,
because the next pass is shown recent rejections so it does not propose the
same reading twice.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel

from app.api.deps import ContainerDep, CurrentUserId
from app.models.experiences import ConsolidationReport, Experience

router = APIRouter(prefix="/experiences", tags=["experiences"])


class ExperienceList(BaseModel):
    items: list[Experience]
    total: int


class RejectRequest(BaseModel):
    reason: str = "rejected by user"


def _not_found() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail="No such experience.")


@router.get("", response_model=ExperienceList, summary="Your experiences")
async def list_experiences(
    user_id: CurrentUserId, container: ContainerDep, include_retired: bool = False
) -> ExperienceList:
    items = await container.experience_service.list(
        user_id, include_retired=include_retired
    )
    return ExperienceList(items=items, total=len(items))


@router.post(
    "/consolidate",
    response_model=ConsolidationReport,
    summary="Read new conversations for experiences now",
)
async def consolidate(
    user_id: CurrentUserId, container: ContainerDep
) -> ConsolidationReport:
    """What the nightly pass does, on demand. One LLM call per conversation
    not read before; nothing at all when every conversation has been."""
    return await container.experience_service.consolidate(user_id)


@router.post("/{experience_id}/confirm", response_model=Experience)
async def confirm(
    experience_id: str, user_id: CurrentUserId, container: ContainerDep
) -> Experience:
    row = await container.experience_service.confirm(experience_id, user_id=user_id)
    if row is None:
        raise _not_found()
    return row


@router.post("/{experience_id}/reject", response_model=Experience)
async def reject(
    experience_id: str,
    body: RejectRequest,
    user_id: CurrentUserId,
    container: ContainerDep,
) -> Experience:
    row = await container.experience_service.reject(
        experience_id, user_id=user_id, reason=body.reason
    )
    if row is None:
        raise _not_found()
    return row
