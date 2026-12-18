"""The Lifeline: a day as a growing line, and a life as a run of days.

`GET /v1/lifeline` is one day's branches (today by default, live while
recording). `GET /v1/lifeline/life` is every day since the first recording,
for the calendar and the zoomed-out Life view.
"""

from __future__ import annotations

import datetime as dt
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import AuthServiceDep, CurrentUserId, DayServiceDep
from app.api.v1.day import _timezone
from app.models.day import LifelineDay, LifeSpan

router = APIRouter(prefix="/lifeline", tags=["lifeline"])


@router.get("", response_model=LifelineDay, summary="One day as a line with a branch per conversation")
async def lifeline(
    user_id: CurrentUserId,
    service: DayServiceDep,
    auth: AuthServiceDep,
    date: Annotated[dt.date | None, Query()] = None,
    tz: Annotated[str | None, Query()] = None,
) -> LifelineDay:
    return await service.lifeline(
        user_id=user_id, tz=tz or await _timezone(auth, user_id), date=date
    )


@router.get("/life", response_model=LifeSpan, summary="Every day since the first recording")
async def life(
    user_id: CurrentUserId,
    service: DayServiceDep,
    auth: AuthServiceDep,
    tz: Annotated[str | None, Query()] = None,
) -> LifeSpan:
    return await service.life(user_id=user_id, tz=tz or await _timezone(auth, user_id))
