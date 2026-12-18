"""What the phone's background job asks for. See `services/notices.py`."""

from __future__ import annotations

import datetime as dt
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import ContainerDep, CurrentUserId
from app.services.notices import NoticeList

router = APIRouter(prefix="/notices", tags=["notices"])


@router.get("", response_model=NoticeList, summary="Notifications since a moment")
async def list_notices(
    container: ContainerDep,
    user_id: CurrentUserId,
    after: Annotated[dt.datetime | None, Query()] = None,
) -> NoticeList:
    return await container.notice_service.since(user_id, after)
