"""Feedback on answers and drafts, and the preferences learnt from it."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Response, status

from app.api.deps import ContainerDep, CurrentUserId
from app.models.feedback import FeedbackReceipt, FeedbackRequest, PreferenceList
from app.services.feedback import FeedbackService

router = APIRouter(prefix="/feedback", tags=["feedback"])


def _service(container: ContainerDep) -> FeedbackService:
    return container.feedback_service


ServiceDep = Annotated[FeedbackService, Depends(_service)]


@router.post(
    "",
    response_model=FeedbackReceipt,
    summary="Rate an answer or a draft. Says what it changed.",
)
async def give_feedback(
    body: FeedbackRequest, user_id: CurrentUserId, service: ServiceDep
) -> FeedbackReceipt:
    return await service.record(body, user_id=user_id)


@router.get(
    "/preferences",
    response_model=PreferenceList,
    summary="Everything learnt from your feedback, newest first",
)
async def list_preferences(user_id: CurrentUserId, service: ServiceDep) -> PreferenceList:
    return PreferenceList(preferences=await service.preferences(user_id))


@router.delete("/preferences/{preference_id}", status_code=status.HTTP_204_NO_CONTENT)
async def forget_preference(
    preference_id: str, user_id: CurrentUserId, service: ServiceDep
) -> Response:
    await service.forget(preference_id, user_id=user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
