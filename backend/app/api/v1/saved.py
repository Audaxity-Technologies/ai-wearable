"""Putting something into your memory that you did not say.

Four routes, no extraction. What arrives is stored as it arrived; anything
done with it later is a separate decision made against the original.
"""

from __future__ import annotations

import datetime as dt
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Response, status

from app.api.deps import AuthServiceDep, CurrentUserId, SavedServiceDep
from app.models.saved import (
    MAX_TEXT,
    SavedItemList,
    SavedItemResponse,
    SaveRequest,
)

router = APIRouter(prefix="/saved", tags=["saved"])

MAX_LIMIT = 200


async def _timezone(auth: AuthServiceDep, user_id: str) -> str:
    """The user's own zone, which decides what "today" means for the
    same-day re-share rule. Falls back rather than failing, as elsewhere."""
    try:
        return (await auth.get_user(user_id)).tz
    except Exception:
        return "UTC"


@router.post(
    "",
    response_model=SavedItemResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Save a link or a piece of text",
)
async def save(
    body: SaveRequest,
    user_id: CurrentUserId,
    service: SavedServiceDep,
    auth: AuthServiceDep,
) -> SavedItemResponse:
    """Idempotent within a day for the same link.

    Re-sharing something on the same day is one act, so it updates rather
    than duplicating. The same link next week is a new save, because
    something coming back up a week later is the interesting part.
    """
    text = body.text.strip()
    if not text:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Nothing to save.",
        )
    if len(text) > MAX_TEXT:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"That is longer than {MAX_TEXT} characters.",
        )
    return SavedItemResponse.from_domain(
        await service.save(
            text,
            user_id=user_id,
            tz=await _timezone(auth, user_id),
            title=body.title,
            source_app=body.source_app,
            note=body.note,
            saved_at=body.saved_at,
        )
    )


@router.get("", response_model=SavedItemList, summary="What you have saved")
async def list_saved(
    user_id: CurrentUserId,
    service: SavedServiceDep,
    since: Annotated[dt.datetime | None, Query()] = None,
    until: Annotated[dt.datetime | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 50,
) -> SavedItemList:
    rows, total = await service.list_items(
        user_id=user_id, limit=limit, since=since, until=until
    )
    return SavedItemList(
        items=[SavedItemResponse.from_domain(row) for row in rows],
        total=total,
    )


@router.get("/{item_id}", response_model=SavedItemResponse)
async def get_saved(
    item_id: str, user_id: CurrentUserId, service: SavedServiceDep
) -> SavedItemResponse:
    item = await service.get(item_id, user_id=user_id)
    if item is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Not found."
        )
    return SavedItemResponse.from_domain(item)


@router.delete("/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_saved(
    item_id: str, user_id: CurrentUserId, service: SavedServiceDep
) -> Response:
    """Deletes. There is no archive and no soft delete: the user put this
    here deliberately and can take it back out the same way."""
    if not await service.delete(item_id, user_id=user_id):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Not found."
        )
    return Response(status_code=status.HTTP_204_NO_CONTENT)
