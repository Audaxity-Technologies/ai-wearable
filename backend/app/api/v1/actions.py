"""Action and approval routes.

`/approve` is the only path to execution anywhere in the system.
"""

from __future__ import annotations

import datetime as dt
from typing import Annotated

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field, model_validator

from app.api.deps import ApprovalServiceDep, ContainerDep, CurrentUserId
from app.models.actions import ActionStatus
from app.models.dto import (
    ActionList,
    ActionResponse,
    RejectActionRequest,
    UpdateActionRequest,
)

router = APIRouter(prefix="/actions", tags=["actions"])


def _to_list(actions) -> ActionList:
    return ActionList(
        actions=[ActionResponse.from_domain(a) for a in actions],
        total=len(actions),
        needs_clarification_count=sum(
            1 for a in actions if a.needs_clarification
        ),
    )


@router.get(
    "/pending",
    response_model=ActionList,
    summary="The approval inbox: actions awaiting a decision",
)
async def list_pending(
    service: ApprovalServiceDep,
    user_id: CurrentUserId,
) -> ActionList:
    return _to_list(await service.list_pending(user_id=user_id))


@router.get("", response_model=ActionList, summary="List actions")
async def list_actions(
    service: ApprovalServiceDep,
    user_id: CurrentUserId,
    action_status: Annotated[ActionStatus | None, Query(alias="status")] = None,
    session_id: Annotated[str | None, Query()] = None,
) -> ActionList:
    return _to_list(
        await service.list_actions(
            user_id=user_id, status=action_status, session_id=session_id
        )
    )


# --- approved aloud, to be set on the phone ----------------------------------


@router.get(
    "/to-carry-out",
    response_model=ActionList,
    summary="Approved by voice and waiting for the phone to set them",
)
async def to_carry_out(service: ApprovalServiceDep, user_id: CurrentUserId) -> ActionList:
    """`carry: claimed` here means a phone took it and never said how it went."""
    return _to_list(await service.to_carry_out(user_id))


class ClaimRequest(BaseModel):
    #: The user looked, and it was not set.
    again: bool = False


class Claimed(BaseModel):
    yours: bool


@router.post("/{action_id}/claim", response_model=Claimed, summary="Take it, once")
async def claim_action(
    action_id: str, body: ClaimRequest, user_id: CurrentUserId, service: ApprovalServiceDep
) -> Claimed:
    return Claimed(yours=await service.claim(action_id, user_id=user_id, again=body.again))


class OtherTime(BaseModel):
    date: dt.date
    time: dt.time


class AnotherTimeRequest(BaseModel):
    """What to move, and where to. One of the two ids."""

    action_id: str | None = None
    task_id: str | None = None
    times: list[OtherTime] = Field(min_length=1, max_length=2)

    @model_validator(mode="after")
    def one_thing(self) -> AnotherTimeRequest:
        if (self.action_id is None) == (self.task_id is None):
            raise ValueError("Give an action_id or a task_id.")
        return self


@router.post(
    "/another-time",
    response_model=ActionResponse,
    summary="Draft a message asking to move something. Sends and moves nothing.",
)
async def another_time(
    body: AnotherTimeRequest, user_id: CurrentUserId, container: ContainerDep
) -> ActionResponse:
    """The draft waits in Approvals. Asked again, the same one is refreshed,
    unless the user has already rewritten it."""
    return ActionResponse.from_domain(
        await container.another_time_service.draft(
            user_id,
            action_id=body.action_id,
            task_id=body.task_id,
            times=[(when.date, when.time) for when in body.times],
        )
    )


class CarriedRequest(BaseModel):
    result: str = Field(max_length=1000)


@router.post("/{action_id}/carried", response_model=ActionResponse, summary="Say what was done")
async def carried_action(
    action_id: str, body: CarriedRequest, user_id: CurrentUserId, service: ApprovalServiceDep
) -> ActionResponse:
    return ActionResponse.from_domain(
        await service.carried(action_id, user_id=user_id, result=body.result)
    )


@router.get("/{action_id}", response_model=ActionResponse)
async def get_action(
    action_id: str, user_id: CurrentUserId, service: ApprovalServiceDep
) -> ActionResponse:
    return ActionResponse.from_domain(await service.get(action_id, user_id=user_id))


@router.patch(
    "/{action_id}",
    response_model=ActionResponse,
    summary="Edit a proposed action before deciding on it",
)
async def edit_action(
    action_id: str,
    body: UpdateActionRequest,
    user_id: CurrentUserId,
    service: ApprovalServiceDep,
) -> ActionResponse:
    action = await service.edit(
        action_id,
        title=body.title,
        date=body.date,
        time=body.time,
        action_type=body.type,
        message=body.message,
        user_id=user_id,
    )
    return ActionResponse.from_domain(action)


@router.post(
    "/{action_id}/approve",
    response_model=ActionResponse,
    summary="Approve and execute. Idempotent: safe to retry.",
)
async def approve_action(
    action_id: str, user_id: CurrentUserId, service: ApprovalServiceDep
) -> ActionResponse:
    return ActionResponse.from_domain(await service.approve(action_id, user_id=user_id))


@router.post(
    "/{action_id}/reject",
    response_model=ActionResponse,
    summary="Reject an action. It will not be proposed again.",
)
async def reject_action(
    action_id: str,
    body: RejectActionRequest,
    user_id: CurrentUserId,
    service: ApprovalServiceDep,
) -> ActionResponse:
    return ActionResponse.from_domain(
        await service.reject(action_id, reason=body.reason, user_id=user_id)
    )


@router.post(
    "/{action_id}/remove",
    response_model=ActionResponse,
    summary="Take back a reminder that was set. Only one with no task behind it.",
)
async def remove_action(
    action_id: str, user_id: CurrentUserId, service: ApprovalServiceDep
) -> ActionResponse:
    return ActionResponse.from_domain(await service.remove(action_id, user_id=user_id))
