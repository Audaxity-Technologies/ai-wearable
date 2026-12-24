"""What the audio is costing, and removing it without losing the memory.

## Why audio needs a policy and the rest does not

Everything else here is text and stays small. Audio is not: 38 minutes of
real recording is 36 MB, so a device worn for a working day produces
hundreds of megabytes a week and never stops. On an always-listening
product that is two problems at once - a disk that fills, and a growing
archive of other people's voices that nobody asked to keep.

## Deleting audio is not deleting the recording

The transcript, the utterances, the analysis and the day ring are all
still true after the audio is gone. So the segment record stays, with
`audio_deleted_at` set, and the day still shows what happened. A purge
that removed the segments too would make a recorded afternoon look like
one that never happened, which is exactly what the capture receipt exists
to prevent.

What is actually lost is the ability to re-transcribe. That matters - a
better model next year would do a better job of the Hindi - so this is
never automatic unless the user has asked for it.

## Off by default, and that is deliberate

The timid reading is that an always-listening app should delete
aggressively. The honest one is that audio is the only primary record
here: everything else is derived FROM it and can be rebuilt, and it
cannot. Deleting someone's primary record on their behalf, by default, to
manage a risk they have not been shown, is not a decision this layer gets
to make.

So the default keeps everything, the app shows plainly how much is held
and how old it is, and a purge happens when the user says so - either once,
or as a standing instruction via `audio_retention_days`.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable

from app.core.logging import get_logger, log_event
from app.core.time_utils import utc_now
from app.models.domain import Segment, Session
from app.models.storage import PurgeResult, StorageReport
from app.repositories.base import BlobStore, Repository
from app.repositories.private import showing_private

logger = get_logger(__name__)

#: Buckets the report breaks storage into, in days. Chosen to answer the
#: question a user actually has - "what could I free up?" - rather than to
#: describe the distribution.
AGE_BUCKETS = (7, 30, 90)


class StorageService:
    def __init__(
        self,
        *,
        segments: Repository[Segment],
        sessions: Repository[Session],
        blobs: BlobStore,
    ) -> None:
        self._segments = segments
        self._sessions = sessions
        self._blobs = blobs

    async def report(
        self, *, user_id: str, now: dt.datetime | None = None
    ) -> StorageReport:
        """How much audio is held, how old, and what a purge would free.

        Measured from the blob store rather than from `Segment.size_bytes`,
        because the two drift: a blob deleted by hand, or an upload that
        failed after the record was written, would otherwise be counted
        forever.
        """
        moment = now or utc_now()
        rows = await self._with_audio(user_id)

        total = 0
        oldest: dt.datetime | None = None
        newest: dt.datetime | None = None
        freeable = {days: 0 for days in AGE_BUCKETS}

        for segment in rows:
            size = await self._blobs.size(segment.blob_key)
            if size <= 0:
                # The record says there is audio and there is not. Counted
                # nowhere, so the total stays true to the disk.
                continue
            total += size
            if oldest is None or segment.started_at < oldest:
                oldest = segment.started_at
            if newest is None or segment.started_at > newest:
                newest = segment.started_at
            for days in AGE_BUCKETS:
                if segment.started_at < moment - dt.timedelta(days=days):
                    freeable[days] += size

        return StorageReport(
            audio_bytes=total,
            audio_files=sum(1 for _ in rows),
            oldest_recording=oldest,
            newest_recording=newest,
            freeable_bytes={str(days): value for days, value in freeable.items()},
            generated_at=moment,
        )

    async def purge_audio(
        self,
        *,
        user_id: str,
        older_than_days: int,
        now: dt.datetime | None = None,
    ) -> PurgeResult:
        """Delete audio older than a cutoff. Everything derived stays.

        `older_than_days` of 0 would mean "everything, including the
        conversation still being processed", so it is refused: a standing
        policy that deletes what just arrived is not retention, it is a
        pipeline that eats its own input. Deleting everything is still
        possible, deliberately, by deleting the conversations themselves.
        """
        if older_than_days < 1:
            raise ValueError("older_than_days must be at least 1")

        moment = now or utc_now()
        cutoff = moment - dt.timedelta(days=older_than_days)

        removed = 0
        freed = 0
        for segment in await self._with_audio(user_id):
            if segment.started_at >= cutoff:
                continue
            size = await self._blobs.size(segment.blob_key)
            await self._blobs.delete(segment.blob_key)
            segment.audio_deleted_at = moment
            segment.touch()
            await self._segments.put(segment)
            removed += 1
            freed += size

        if removed:
            log_event(
                logger,
                "storage.audio_purged",
                user_id=user_id,
                older_than_days=older_than_days,
                segments=removed,
                bytes_freed=freed,
            )
        return PurgeResult(
            segments_affected=removed,
            bytes_freed=freed,
            cutoff=cutoff,
        )

    async def apply_retention(
        self,
        *,
        retention_days: int,
        now: dt.datetime | None = None,
    ) -> PurgeResult:
        """The standing instruction, across every account.

        Zero means keep, which is the default and the only value that
        changes nothing. Run at startup and after a conversation finishes,
        so the policy holds without a scheduler to go wrong.
        """
        if retention_days < 1:
            return PurgeResult(segments_affected=0, bytes_freed=0, cutoff=None)

        total = PurgeResult(segments_affected=0, bytes_freed=0, cutoff=None)
        # Private recordings are kept no longer than any other.
        with showing_private():
            users = await self._users_with_audio()
        for user_id in users:
            with showing_private():
                result = await self.purge_audio(
                    user_id=user_id, older_than_days=retention_days, now=now
                )
            total = PurgeResult(
                segments_affected=total.segments_affected
                + result.segments_affected,
                bytes_freed=total.bytes_freed + result.bytes_freed,
                cutoff=result.cutoff,
            )
        return total

    # --- internals --------------------------------------------------------

    async def _with_audio(self, user_id: str) -> list[Segment]:
        """Segments whose audio we still believe we hold."""
        rows = await self._segments.list(user_id=user_id)
        return [row for row in rows if row.audio_deleted_at is None]

    async def _users_with_audio(self) -> Iterable[str]:
        rows = await self._segments.list()
        return {row.user_id for row in rows if row.audio_deleted_at is None}
