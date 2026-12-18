"""What the records notice, what the week held, and who you are about to see.

Three reads, all derived and none of them stored, so every one can be
called as often as the app likes without the answer drifting from the data
it came from.
"""

from __future__ import annotations

import datetime as dt
from typing import Annotated

from fastapi import APIRouter, Query

from app.api.deps import (
    AuthServiceDep,
    CurrentUserId,
    DayServiceDep,
    InsightServiceDep,
)
from app.models.noticing import MAX_NOTICINGS, NoticingList, PrepBrief, WeeklyReview

router = APIRouter(tags=["insights"])

#: More than this is not a list the user reads, it is a list they close.
#: See `models/noticing` for why the cap is the feature.
MAX_LIMIT = 20


async def _timezone(auth: AuthServiceDep, user_id: str) -> str:
    """The user's own zone. Falls back rather than failing, as elsewhere."""
    try:
        return (await auth.get_user(user_id)).tz
    except Exception:
        return "UTC"


@router.get(
    "/noticings",
    response_model=NoticingList,
    summary="Things worth your attention that nobody asked about",
)
async def noticings(
    user_id: CurrentUserId,
    service: InsightServiceDep,
    auth: AuthServiceDep,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = MAX_NOTICINGS,
) -> NoticingList:
    """Ranked and capped, not filtered.

    Every candidate competes with every other, so a quiet week returns two
    things and a heavy one still returns a handful. `considered` says how
    many there were, so the app can be honest about what it is not showing.
    """
    return await service.noticings(
        user_id=user_id,
        tz=await _timezone(auth, user_id),
        limit=limit,
    )


@router.get(
    "/review/week",
    response_model=WeeklyReview,
    summary="Where the week actually went",
)
async def week(
    user_id: CurrentUserId,
    service: DayServiceDep,
    auth: AuthServiceDep,
    end: Annotated[dt.date | None, Query()] = None,
) -> WeeklyReview:
    """Seven days ending today, or ending on `end`.

    Built from the same arcs the day ring draws, so the two can never
    disagree.
    """
    return await service.review_week(
        user_id=user_id,
        tz=await _timezone(auth, user_id),
        end=end,
    )


@router.get(
    "/people/{person_id}/brief",
    response_model=PrepBrief,
    summary="Everything open with one person, before you see them",
)
async def brief(
    person_id: str,
    user_id: CurrentUserId,
    service: InsightServiceDep,
    auth: AuthServiceDep,
) -> PrepBrief:
    """Pulled, never pushed.

    No cap and no ranking: the user asked for this at the one moment it
    cannot be noise.
    """
    return await service.prep_brief(
        person_id,
        user_id=user_id,
        tz=await _timezone(auth, user_id),
    )
