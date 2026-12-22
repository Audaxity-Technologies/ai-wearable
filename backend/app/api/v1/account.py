"""Export everything, or delete everything. See `services/account.py`."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Response, status
from pydantic import BaseModel

from app.api.deps import AuthServiceDep, ContainerDep, CurrentUserId
from app.models.users import verify_password
from app.services.account import AccountService

router = APIRouter(prefix="/account", tags=["account"])


def _service(container) -> AccountService:  # noqa: ANN001
    return AccountService(
        collections=container.collections,
        blobs=container.blobs,
        vectors=container.vectors,
    )


@router.get("/export", summary="Every record this account holds, as JSON")
async def export_account(user_id: CurrentUserId, container: ContainerDep) -> dict:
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
async def erase_account(
    body: EraseRequest,
    user_id: CurrentUserId,
    auth: AuthServiceDep,
    container: ContainerDep,
) -> Response:
    user = await auth.get_user(user_id)
    if not verify_password(body.password, user.password_hash):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "That password is not right.")
    await _service(container).erase(user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
