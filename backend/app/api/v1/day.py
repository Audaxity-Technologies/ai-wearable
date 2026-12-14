"""One day, as a ring.

Three reads. `GET /v1/day` is the ring itself; `GET /v1/day/days` is the
strip of recent days, which exists so the user can see at a glance which days
have anything on them at all; `GET /v1/day/recap` is what was actually said
on one day, which is the question people ask about yesterday.

Both are read-only and derive everything from stored records, so either can
be called repeatedly while a conversation is still being processed.
"""

from __future__ import annotations

import datetime as dt
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import AuthServiceDep, CurrentUserId, DayServiceDep
from app.models.day import DayRecap, DayRing, DaySummaryList

router = APIRouter(prefix="/day", tags=["day"])

#: How far back the strip can look. A month of dots is already more than a
#: thumb can usefully scan.
MAX_DAYS = 60


async def _timezone(auth: AuthServiceDep, user_id: str) -> str:
    """The user's own zone, which decides where one day ends and the next
    begins.

    Falls back rather than failing: a missing user should not turn a day into
    a 404, and UTC is a worse answer than their real zone but a far better
    one than no answer. Same reasoning, and the same shape, as the chat and
    questions endpoints.
    """
    try:
        return (await auth.get_user(user_id)).tz
    except Exception:
        return "UTC"


@router.get(
    "",
    response_model=DayRing,
    summary="What was recorded on one local day, when, where and with whom",
)
async def day(
    user_id: CurrentUserId,
    service: DayServiceDep,
    auth: AuthServiceDep,
    date: Annotated[dt.date | None, Query()] = None,
    tz: Annotated[str | None, Query()] = None,
) -> DayRing:
    """`date` defaults to today in the user's own timezone.

    `tz` is accepted as an override for the rare case where the phone has
    moved and the stored profile has not caught up. It is validated, so an
    unknown zone is a 422 rather than a silently different day.
    """
    return await service.ring(
        user_id=user_id,
        tz=tz or await _timezone(auth, user_id),
        date=date,
    )


@router.get(
    "/days",
    response_model=DaySummaryList,
    summary="Recent days and whether anything was recorded on them",
)
async def days(
    user_id: CurrentUserId,
    service: DayServiceDep,
    auth: AuthServiceDep,
    limit: Annotated[int, Query(ge=1, le=MAX_DAYS)] = 14,
    tz: Annotated[str | None, Query()] = None,
) -> DaySummaryList:
    """Includes empty days on purpose.

    A strip that only showed days with recordings would hide the one fact the
    user most needs: that an afternoon, or a whole day, is missing.
    """
    rows = await service.days(
        user_id=user_id,
        tz=tz or await _timezone(auth, user_id),
        limit=limit,
    )
    return DaySummaryList(days=rows)


@router.get(
    "/recap",
    response_model=DayRecap,
    summary="What happened on a day, rather than how much was recorded",
)
async def recap(
    user_id: CurrentUserId,
    service: DayServiceDep,
    auth: AuthServiceDep,
    date: Annotated[dt.date | None, Query()] = None,
    tz: Annotated[str | None, Query()] = None,
) -> DayRecap:
    """Commitments, decisions and asks from one day, each with its quote.

    Defaults to today. Built from the same arcs the ring draws, so the
    recap and the day screen cannot tell different stories.
    """
    return await service.recap(
        user_id=user_id,
        tz=tz or await _timezone(auth, user_id),
        date=date,
    )
