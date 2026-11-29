"""What the audio costs, and removing it.

Two routes. Neither touches anything derived from the audio: the
transcript, the utterances and the day all survive a purge, because they
are still true after the recording is gone.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, status

from app.api.deps import CurrentUserId, StorageServiceDep
from app.models.storage import PurgeRequest, PurgeResult, StorageReport

router = APIRouter(prefix="/storage", tags=["storage"])


@router.get(
    "",
    response_model=StorageReport,
    summary="How much audio is held, how old, and what a purge would free",
)
async def report(
    user_id: CurrentUserId, service: StorageServiceDep
) -> StorageReport:
    """Measured from the blob store, not from the segment records.

    The two drift - a blob removed by hand, or an upload that failed after
    its record was written - and a figure that counted those would keep
    reporting storage the user cannot free.
    """
    return await service.report(user_id=user_id)


@router.post(
    "/purge",
    response_model=PurgeResult,
    summary="Delete audio older than a cutoff, keeping everything derived",
)
async def purge(
    body: PurgeRequest, user_id: CurrentUserId, service: StorageServiceDep
) -> PurgeResult:
    """Irreversible, and narrower than it sounds.

    The audio goes; the transcript, the utterances, the tasks and the day
    ring stay exactly as they were. What is actually lost is the ability
    to transcribe it again with a better model later.
    """
    try:
        return await service.purge_audio(
            user_id=user_id, older_than_days=body.older_than_days
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
