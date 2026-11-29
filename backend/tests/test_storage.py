"""Audio retention.

The claim under test is not "files get deleted" - that part is easy. It is
that deleting audio does NOT delete the recording: the transcript, the
utterances, the analysis and the segment record all survive, because they
are still true after the audio is gone.

A purge that took the segments with it would make a recorded afternoon
look like one that never happened, which is the exact failure the capture
receipt exists to prevent.
"""

from __future__ import annotations

import datetime as dt

import pytest

from app.container import Container
from app.models.domain import Segment
from app.models.status import SegmentStatus

pytestmark = pytest.mark.anyio

USER = "dev-user"
NOW = dt.datetime(2026, 11, 29, 12, 0, tzinfo=dt.UTC)


async def seed(
    container: Container, *, days_ago: int, seq: int, audio: bytes = b"xxxxxxxxxx"
) -> Segment:
    started = NOW - dt.timedelta(days=days_ago)
    segment = Segment(
        session_id="s1",
        user_id=USER,
        seq=seq,
        started_at=started,
        duration_s=45.0,
        mime_type="audio/m4a",
        size_bytes=len(audio),
        blob_key=f"s1/seg-{seq}.m4a",
        status=SegmentStatus.TRANSCRIBED,
        text="I will send the contract on Monday.",
    )
    await container.blobs.put(segment.blob_key, audio)
    await container.segments_repo.put(segment)
    return segment


# --- the report -----------------------------------------------------------


async def test_the_report_counts_what_is_actually_on_disk(
    container: Container,
) -> None:
    """Disk usage, not plaintext length.

    Asserted as a floor rather than an exact figure because encryption
    adds an envelope per file, and the number the user needs is what the
    disk is actually holding - which is the larger one.
    """
    await seed(container, days_ago=1, seq=0, audio=b"a" * 100)
    await seed(container, days_ago=2, seq=1, audio=b"b" * 50)

    report = await container.storage_service.report(user_id=USER, now=NOW)

    assert report.audio_bytes >= 150
    assert report.audio_files == 2


async def test_a_record_whose_blob_is_gone_is_not_counted(
    container: Container,
) -> None:
    """The record and the disk drift, and the disk wins.

    A blob deleted by hand, or an upload that failed after its row was
    written, would otherwise be reported as storage the user can never
    free - a number that only ever goes up and cannot be acted on.
    """
    segment = await seed(container, days_ago=1, seq=0, audio=b"a" * 100)
    await container.blobs.delete(segment.blob_key)

    report = await container.storage_service.report(user_id=USER, now=NOW)

    assert report.audio_bytes == 0


async def test_the_report_says_what_each_cutoff_would_free(
    container: Container,
) -> None:
    await seed(container, days_ago=2, seq=0, audio=b"a" * 100)
    await seed(container, days_ago=40, seq=1, audio=b"b" * 200)
    await seed(container, days_ago=200, seq=2, audio=b"c" * 400)

    report = await container.storage_service.report(user_id=USER, now=NOW)

    # Relative, not absolute: the envelope size depends on whether
    # encryption is on, but the ordering of the cutoffs does not.
    assert report.freeable_bytes["7"] >= 600
    assert report.freeable_bytes["7"] == report.freeable_bytes["30"]
    assert report.freeable_bytes["90"] >= 400
    assert report.freeable_bytes["90"] < report.freeable_bytes["30"]


async def test_an_empty_account_has_no_oldest_recording(
    container: Container,
) -> None:
    # None rather than a zero date: nothing stored and everything purged
    # look the same here, and both are real states.
    report = await container.storage_service.report(user_id=USER, now=NOW)
    assert report.audio_bytes == 0
    assert report.oldest_recording is None


# --- the purge ------------------------------------------------------------


async def test_purging_removes_the_audio(container: Container) -> None:
    old = await seed(container, days_ago=40, seq=0)
    recent = await seed(container, days_ago=2, seq=1)

    result = await container.storage_service.purge_audio(
        user_id=USER, older_than_days=30, now=NOW
    )

    assert result.segments_affected == 1
    assert not await container.blobs.exists(old.blob_key)
    assert await container.blobs.exists(recent.blob_key)


async def test_purging_keeps_everything_derived_from_the_audio(
    container: Container,
) -> None:
    """The property this whole feature turns on.

    After a purge the day still shows what happened, the transcript still
    reads, and the commitment is still a commitment. Only the ability to
    transcribe it again is gone.
    """
    old = await seed(container, days_ago=40, seq=0)

    await container.storage_service.purge_audio(
        user_id=USER, older_than_days=30, now=NOW
    )

    kept = await container.segments_repo.get(old.id)
    assert kept is not None, "the segment record must outlive its audio"
    assert kept.text == "I will send the contract on Monday."
    assert kept.duration_s == 45.0
    assert kept.status is SegmentStatus.TRANSCRIBED
    # ...and it says plainly that the audio is gone.
    assert kept.audio_deleted_at is not None


async def test_purging_twice_is_not_counted_twice(
    container: Container,
) -> None:
    await seed(container, days_ago=40, seq=0)

    first = await container.storage_service.purge_audio(
        user_id=USER, older_than_days=30, now=NOW
    )
    second = await container.storage_service.purge_audio(
        user_id=USER, older_than_days=30, now=NOW
    )

    assert first.segments_affected == 1
    assert second.segments_affected == 0


async def test_a_cutoff_of_zero_is_refused(container: Container) -> None:
    """Zero would delete the conversation still being processed.

    That is not retention, it is a pipeline eating its own input.
    """
    with pytest.raises(ValueError):
        await container.storage_service.purge_audio(
            user_id=USER, older_than_days=0, now=NOW
        )


async def test_one_account_cannot_purge_another(container: Container) -> None:
    mine = await seed(container, days_ago=40, seq=0)

    result = await container.storage_service.purge_audio(
        user_id="somebody-else", older_than_days=30, now=NOW
    )

    assert result.segments_affected == 0
    assert await container.blobs.exists(mine.blob_key)


# --- the standing policy --------------------------------------------------


async def test_retention_of_zero_keeps_everything(
    container: Container,
) -> None:
    # The default, and the only value that changes nothing.
    old = await seed(container, days_ago=500, seq=0)

    result = await container.storage_service.apply_retention(
        retention_days=0, now=NOW
    )

    assert result.segments_affected == 0
    assert await container.blobs.exists(old.blob_key)


async def test_retention_applies_across_accounts(
    container: Container,
) -> None:
    mine = await seed(container, days_ago=40, seq=0)
    theirs = Segment(
        session_id="s2",
        user_id="other",
        seq=0,
        started_at=NOW - dt.timedelta(days=40),
        duration_s=10.0,
        mime_type="audio/m4a",
        size_bytes=10,
        blob_key="s2/seg-0.m4a",
    )
    await container.blobs.put(theirs.blob_key, b"y" * 10)
    await container.segments_repo.put(theirs)

    result = await container.storage_service.apply_retention(
        retention_days=30, now=NOW
    )

    assert result.segments_affected == 2
    assert not await container.blobs.exists(mine.blob_key)
    assert not await container.blobs.exists(theirs.blob_key)


# --- over HTTP ------------------------------------------------------------


async def test_the_report_endpoint_answers_when_empty(client) -> None:
    response = await client.get("/v1/storage")
    assert response.status_code == 200, response.text
    assert response.json()["audio_bytes"] == 0


async def test_the_purge_endpoint_refuses_zero(client) -> None:
    response = await client.post("/v1/storage/purge", json={"older_than_days": 0})
    assert response.status_code == 422


async def test_the_purge_endpoint_reports_what_it_did(
    client, container: Container
) -> None:
    await seed(container, days_ago=40, seq=0, audio=b"a" * 100)

    response = await client.post(
        "/v1/storage/purge", json={"older_than_days": 30}
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["segments_affected"] == 1
    assert body["bytes_freed"] >= 100
    # The resolved cutoff, so the UI can say what was removed rather than
    # repeating the request back.
    assert body["cutoff"]
