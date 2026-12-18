"""Multi-turn retrieval.

One endpoint does the work. A request without a `thread_id` starts a
thread; one with it continues, inheriting whatever that thread had already
narrowed to. `drop` clears a dimension the user removed; `reset` forgets
the lot and treats the text as a fresh question.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, status

from app.api.deps import AuthServiceDep, ChatServiceDep, CurrentUserId
from app.models.chat import ChatReply, ChatRequest, ChatThread

router = APIRouter(prefix="/chat", tags=["chat"])


async def _timezone(auth: AuthServiceDep, user_id: str) -> str:
    """The user's own zone, which decides what "yesterday" means.

    Falls back rather than failing: a missing user should not turn a
    question into a 404, and UTC is a worse answer than their real zone
    but a far better one than no answer. Same reasoning, and the same
    shape, as the questions endpoint.
    """
    try:
        return (await auth.get_user(user_id)).tz
    except Exception:
        return "UTC"


@router.post(
    "",
    response_model=ChatReply,
    summary="Ask, or follow up on what the thread already narrowed to.",
)
async def send(
    body: ChatRequest,
    user_id: CurrentUserId,
    service: ChatServiceDep,
    auth: AuthServiceDep,
) -> ChatReply:
    text = body.text.strip()
    if not text:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="A question is required.",
        )
    return await service.send(
        text,
        user_id=user_id,
        tz=await _timezone(auth, user_id),
        thread_id=body.thread_id,
        drop=body.drop,
        reset=body.reset,
        since=body.since,
        until=body.until,
        time_label=body.time_label,
    )


@router.get(
    "/threads",
    response_model=list[ChatThread],
    summary="Recent threads, newest first.",
)
async def threads(
    user_id: CurrentUserId, service: ChatServiceDep
) -> list[ChatThread]:
    return await service.threads_for(user_id)


@router.get(
    "/threads/{thread_id}",
    response_model=ChatThread,
    summary="One thread, with every turn.",
)
async def thread(
    thread_id: str, user_id: CurrentUserId, service: ChatServiceDep
) -> ChatThread:
    found = await service.thread(thread_id)
    if found is None or found.user_id != user_id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="No such thread."
        )
    return found
