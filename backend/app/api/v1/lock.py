"""The privacy lock. See `services/lock.py`."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, Request, Response, status
from pydantic import BaseModel, Field, model_validator

from app.api.deps import AuthServiceDep, ContainerDep, CurrentUserId, FreshUnlock, open_while_locked
from app.container import Container
from app.core.errors import NotFoundError
from app.models.dto import SessionList, SessionSummary
from app.models.lock import LockStatus, Unlocked
from app.repositories.private import showing_private
from app.services.lock import ConfirmError, LockedError

router = APIRouter(prefix="/lock", tags=["lock"])


async def _redraw(container: Container, user_id: str) -> None:
    """The graph is drawn from memories, so what is hidden has just changed."""
    if await container.private_index.marked(user_id):
        await container.graph_service.rebuild(user_id)


@router.get("", response_model=LockStatus, summary="Whether the lock is on, and open")
@open_while_locked
async def lock_status(
    request: Request,
    container: ContainerDep,
    user_id: CurrentUserId,
    device_id: Annotated[str | None, Query(max_length=100)] = None,
) -> LockStatus:
    unlock = request.state.unlock
    found = await container.lock_service.status(
        user_id, unlock=unlock, device_id=device_id
    )
    if found.enabled and unlock is not None:
        found.private_conversations = len(await container.private_index.marked(user_id))
    return found


class SetPinRequest(BaseModel):
    pin: str = Field(max_length=20)
    after_seconds: int | None = None


@router.post("/pin", response_model=Unlocked, summary="Turn the lock on, or change the PIN")
async def set_pin(
    body: SetPinRequest, container: ContainerDep, user_id: CurrentUserId, _: FreshUnlock
) -> Unlocked:
    was_on = await container.lock_service.enabled(user_id)
    opened = await container.lock_service.set_pin(
        user_id, body.pin, after_seconds=body.after_seconds
    )
    if not was_on:
        await _redraw(container, user_id)
    return opened


class UnlockRequest(BaseModel):
    """Exactly one way in."""

    pin: str | None = Field(default=None, max_length=20)
    password: str | None = Field(default=None, max_length=200)
    device_id: str | None = Field(default=None, max_length=100)
    challenge: str | None = Field(default=None, max_length=200)
    signature: str | None = Field(default=None, max_length=400)

    @model_validator(mode="after")
    def one_way(self) -> UnlockRequest:
        key = self.device_id and self.challenge and self.signature
        if sum(map(bool, (self.pin, self.password, key))) != 1:
            raise ValueError("Give a PIN, a password, or a signed challenge.")
        return self


@router.post("/open", response_model=Unlocked, summary="Open the lock")
@open_while_locked
async def open_lock(
    body: UnlockRequest,
    container: ContainerDep,
    auth: AuthServiceDep,
    user_id: CurrentUserId,
) -> Unlocked:
    lock = container.lock_service
    if body.pin:
        return await lock.with_pin(user_id, body.pin)
    if body.password:
        return await lock.with_password(await auth.get_user(user_id), body.password)
    return await lock.with_key(
        user_id, str(body.device_id), str(body.challenge), str(body.signature)
    )


class DeviceRequest(BaseModel):
    device_id: str = Field(min_length=1, max_length=100)


class Challenge(BaseModel):
    challenge: str


@router.post("/challenge", response_model=Challenge, summary="A question for the phone's key")
@open_while_locked
async def challenge(
    body: DeviceRequest, container: ContainerDep, user_id: CurrentUserId
) -> Challenge:
    return Challenge(challenge=container.lock_service.challenge(user_id, body.device_id))


class KeyRequest(DeviceRequest):
    public_key: str = Field(max_length=400)


@router.post("/device", status_code=status.HTTP_204_NO_CONTENT, summary="Use this phone's fingerprint")
async def add_device(
    body: KeyRequest, container: ContainerDep, user_id: CurrentUserId, _: FreshUnlock
) -> Response:
    await container.lock_service.add_key(user_id, body.device_id, body.public_key)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("/device/{device_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_device(
    device_id: str, container: ContainerDep, user_id: CurrentUserId, _: FreshUnlock
) -> Response:
    await container.lock_service.remove_key(user_id, device_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/renew", response_model=Unlocked, summary="Stay open while in use")
async def renew(
    request: Request, container: ContainerDep, user_id: CurrentUserId
) -> Unlocked:
    if request.state.unlock is None:
        raise LockedError("Audaxity is locked.")
    return await container.lock_service.renew(user_id, request.state.unlock)


class AfterRequest(BaseModel):
    after_seconds: int


@router.patch("", status_code=status.HTTP_204_NO_CONTENT, summary="How soon it locks")
async def set_after(
    body: AfterRequest, container: ContainerDep, user_id: CurrentUserId, _: FreshUnlock
) -> Response:
    await container.lock_service.set_after(user_id, body.after_seconds)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post("/everywhere", status_code=status.HTTP_204_NO_CONTENT, summary="Lock every device now")
@open_while_locked
async def lock_everywhere(container: ContainerDep, user_id: CurrentUserId) -> Response:
    """Open even while locked: it can only close things."""
    await container.lock_service.lock_everywhere(user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.delete("", status_code=status.HTTP_204_NO_CONTENT, summary="Turn the lock off")
async def turn_off(container: ContainerDep, user_id: CurrentUserId, _: FreshUnlock) -> Response:
    await container.lock_service.turn_off(user_id)
    await _redraw(container, user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- private conversations ---------------------------------------------------


@router.get("/private", response_model=SessionList, summary="Conversations marked private")
async def private_conversations(
    container: ContainerDep, user_id: CurrentUserId, _: FreshUnlock
) -> SessionList:
    marked = await container.private_index.marked(user_id)
    with showing_private():
        rows = [
            s
            for s in await container.session_service.list_sessions(user_id=user_id)
            if s.id in marked
        ]
    return SessionList(sessions=[SessionSummary.from_domain(s) for s in rows])


class PrivateRequest(BaseModel):
    private: bool


@router.post(
    "/private/{session_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Hide a conversation from everything but this screen, or bring it back",
)
async def set_private(
    session_id: str,
    body: PrivateRequest,
    request: Request,
    container: ContainerDep,
    user_id: CurrentUserId,
) -> Response:
    if not await container.lock_service.enabled(user_id):
        raise LockedError("Turn on the lock first, in Settings.")
    if not body.private and not request.state.unlock.fresh:
        raise ConfirmError("Confirm it is you.")
    with showing_private():
        session = await container.sessions_repo.get(session_id)
        if session is None or session.user_id != user_id:
            raise NotFoundError(f"Session not found: {session_id}")
        await container.private_index.mark(session, body.private)
    await _redraw(container, user_id)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
