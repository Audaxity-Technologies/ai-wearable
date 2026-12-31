"""What the phone's background job asks for. See `services/notices.py`."""

from __future__ import annotations

import datetime as dt
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import ContainerDep, CurrentUserId, open_while_locked
from app.services.briefing import HIDDEN_NOTICE
from app.services.notices import NoticeList

router = APIRouter(prefix="/notices", tags=["notices"])


@router.get("", response_model=NoticeList, summary="Notifications since a moment")
@open_while_locked
async def list_notices(
    container: ContainerDep,
    user_id: CurrentUserId,
    after: Annotated[dt.datetime | None, Query()] = None,
) -> NoticeList:
    found = await container.notice_service.since(user_id, after)
    if await container.lock_service.enabled(user_id):
        # Also those written before the lock was turned on.
        found.notices = [
            n if n.kind == "wake_request" else n.model_copy(update={**HIDDEN_NOTICE, "times": []})
            for n in found.notices
        ]
    return found
