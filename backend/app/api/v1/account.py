"""Export everything, or delete everything. See `services/account.py`."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Response, status
from pydantic import BaseModel

from app.api.deps import AuthServiceDep, ContainerDep, CurrentUserId, FreshUnlock, open_while_locked
from app.models.users import verify_password
from app.services.account import AccountService
from app.services.activity import Disappointment

router = APIRouter(prefix="/account", tags=["account"])


def _service(container) -> AccountService:  # noqa: ANN001
    return AccountService(
        collections=container.collections,
        blobs=container.blobs,
        vectors=container.vectors,
    )


@router.get("/export", summary="Every record this account holds, as JSON")
async def export_account(
    user_id: CurrentUserId, container: ContainerDep, _: FreshUnlock
) -> dict:
    return await _service(container).export(user_id)


class EraseRequest(BaseModel):
    #: Asked again on purpose: this cannot be undone, and a phone left
    #: unlocked should not be enough to do it.
    password: str


@router.post(
    "/erase",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete the account and everything in it. Cannot be undone.",
)
@open_while_locked
async def erase_account(
    body: EraseRequest,
    user_id: CurrentUserId,
    auth: AuthServiceDep,
    container: ContainerDep,
) -> Response:
    user = await auth.get_user(user_id)
    if await container.lock_service.enabled(user_id):
        # Counted, so this is not a quiet place to guess the password.
        await container.lock_service.with_password(user, body.password)
    elif not verify_password(body.password, user.password_hash):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "That password is not right.")
    await _service(container).erase(user_id)
    container.lock_service.forget(user_id)
    container.private_index.forget(user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- "How would you feel without it?" ---------------------------------------

#: Asked once someone has used the app on this many days: early enough to
#: hear from people who drift away, late enough that the answer means something.
SURVEY_AFTER_DAYS = 5


class SurveyState(BaseModel):
    due: bool
    answer: Disappointment | None = None
    active_days: int


class SurveyRequest(BaseModel):
    answer: Disappointment


@router.get("/survey", response_model=SurveyState, summary="Whether to ask the question")
async def survey_state(user_id: CurrentUserId, container: ContainerDep) -> SurveyState:
    answered = await container.activity.answered(user_id)
    days = await container.activity.active_days(user_id)
    return SurveyState(
        due=answered is None and days >= SURVEY_AFTER_DAYS,
        answer=answered.answer if answered else None,
        active_days=days,
    )


@router.post("/survey", response_model=SurveyState, summary="Answer it")
async def answer_survey(
    body: SurveyRequest, user_id: CurrentUserId, container: ContainerDep
) -> SurveyState:
    days = await container.activity.active_days(user_id)
    await container.activity.answer(user_id, body.answer, days_in=days)
    return SurveyState(due=False, answer=body.answer, active_days=days)
