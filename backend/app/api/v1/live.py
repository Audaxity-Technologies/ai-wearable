"""The live conversation socket. See `services/live.py`.

The first frame is JSON with the access token, and the unlock token when the
privacy lock is on. Nothing else is accepted until both have been checked. Not in the URL, where a token would be written to
every access log on the way.

Then, phone to server: binary 16 kHz mono PCM, and JSON - `done`, `tap` (Yes or
No on the card), `unlock` (a new unlock token, after a voice that was not the
owner's), `plan` (the answer to the server's own `plan`, by `id`: `text`,
`overlaps`, `other`).
Server to phone: binary 24 kHz mono PCM to play, and JSON - `ready`,
`transcript`, `working`, `sources`, `interrupted`, `turn_complete`, `ended`,
`offer` (what is being agreed to), `decided`, `who`, `vouched`, `plan` (what is
on at this time? only the phone can see its calendar), `error`.

`"can": ["approvals"]` in the first frame says the app can show and carry out a
spoken approval, and `"plan"` that it can answer a `plan`; `"about": "approvals"` starts with what is waiting.
"""

from __future__ import annotations

import asyncio
import json
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from app.container import Container
from app.core.logging import get_logger, log_event
from app.services.live import AlreadyTalking

logger = get_logger(__name__)
router = APIRouter(prefix="/live", tags=["live"])

REFUSED = 1008
UNAVAILABLE = 1011
HANDSHAKE_SECONDS = 10


@router.websocket("")
async def live(socket: WebSocket) -> None:
    container: Container = socket.app.state.container
    await socket.accept()
    try:
        opening = json.loads(
            await asyncio.wait_for(socket.receive_text(), HANDSHAKE_SECONDS)
        )
        user = await container.auth_service.user_from_token(str(opening["token"]))
        unlock = opening.get("unlock")
    except WebSocketDisconnect:
        return
    except Exception:  # noqa: BLE001 - one answer for every reason
        await socket.close(REFUSED, "Sign in to continue.")
        return

    lock = container.lock_service

    async def still_open() -> bool:
        return not await lock.enabled(user.id) or bool(await lock.check(user.id, unlock))

    if not await still_open():
        await socket.close(REFUSED, "Audaxity is locked.")
        return

    service = container.live_service
    if not service.available:
        await socket.close(UNAVAILABLE, "Live conversation is not set up on the server.")
        return

    async def receive() -> bytes | str | None:
        frame = await socket.receive()
        if frame["type"] == "websocket.disconnect":
            return None
        return frame.get("bytes") or frame.get("text") or ""

    async def send(message: bytes | dict[str, Any]) -> None:
        if isinstance(message, bytes):
            await socket.send_bytes(message)
        else:
            await socket.send_text(json.dumps(message, ensure_ascii=False))

    can = opening.get("can") or []
    try:
        await service.converse(
            user, receive, send, still_open=still_open,
            may_decide="approvals" in can,
            sees_plan="plan" in can,
            go_through=opening.get("about") == "approvals",
        )
        await socket.close()
    except AlreadyTalking:
        await socket.close(REFUSED, "You already have a live conversation open.")
    except WebSocketDisconnect:
        pass
    except Exception as error:  # noqa: BLE001
        log_event(logger, "live.failed", error=repr(error)[:300])
        limited = "quota" in str(error).lower() or "429" in str(error)
        try:
            await socket.close(
                UNAVAILABLE,
                "The voice service has reached its free limit for now."
                if limited
                else "The live conversation stopped. Ask still works.",
            )
        except Exception:  # noqa: BLE001 - the phone went first
            pass
