"""Recordings the phone never said were over."""

from __future__ import annotations

import datetime as dt
import uuid

import pytest

from app.models.status import SessionStatus
from app.services.sessions import LEFT_OPEN_AFTER
from tests.test_api_ingest import open_session, upload_form


async def _send(client, wav_bytes, session_id: str, segment_id: str | None = None, seq: int = 0):
    return await client.post(
        "/v1/ingest/audio",
        data=upload_form(session_id, segment_id or str(uuid.uuid4()), seq),
        files={"file": ("seg.wav", wav_bytes, "audio/wav")},
    )


async def _age(container, session_id: str, *, session=True, segments=True) -> None:
    """As if nothing had happened to it for longer than the server waits."""
    old = dt.datetime.now(dt.UTC) - LEFT_OPEN_AFTER * 2
    if session:
        row = await container.sessions_repo.get(session_id)
        row.updated_at = old
        await container.sessions_repo.put(row)
    if segments:
        for item in await container.segments_repo.list(session_id=session_id):
            item.updated_at = old
            await container.segments_repo.put(item)


@pytest.fixture
async def left_open(client, container, wav_bytes) -> str:
    session_id = await open_session(client)
    assert (await _send(client, wav_bytes, session_id)).status_code == 202
    await container.pipeline.drain()
    await _age(container, session_id)
    return session_id


async def _finish(container) -> int:
    count = await container.session_service.finish_left_open()
    await container.pipeline.drain()
    return count


async def test_a_forgotten_recording_gets_its_summary(container, left_open) -> None:
    assert await _finish(container) == 1
    session = await container.sessions_repo.get(left_open)
    assert session.status is SessionStatus.READY and session.transcript
    assert await container.analyses_repo.get(left_open) is not None
    assert await _finish(container) == 0


@pytest.mark.parametrize("what", ["session", "segments"])
async def test_one_that_moved_lately_is_left_alone(client, container, wav_bytes, what) -> None:
    session_id = await open_session(client)
    await _send(client, wav_bytes, session_id)
    await container.pipeline.drain()
    await _age(container, session_id, **{what: False})
    assert await _finish(container) == 0
    assert (await container.sessions_repo.get(session_id)).is_open


async def test_one_with_no_audio_yet_is_left_alone(client, container) -> None:
    """Its audio may still be on the phone, waiting for a connection."""
    session_id = await open_session(client)
    await _age(container, session_id)
    assert await _finish(container) == 0
    assert (await container.sessions_repo.get(session_id)).is_open


async def test_late_audio_opens_it_again_and_is_in_the_summary(client, container, wav_bytes, left_open) -> None:
    await _finish(container)
    tasks = len(await container.tasks_repo.list())
    assert (await _send(client, wav_bytes, left_open, seq=1)).status_code == 202
    assert (await container.sessions_repo.get(left_open)).is_open

    await client.post(f"/v1/sessions/{left_open}/close")
    await container.pipeline.drain()
    session = await container.sessions_repo.get(left_open)
    assert session.status is SessionStatus.READY and len(session.segment_ids) == 2
    assert len(await container.tasks_repo.list()) == tasks, "the same talk, not a second one"


async def test_late_audio_during_the_summary_is_asked_to_wait(client, container, wav_bytes, left_open) -> None:
    await _finish(container)
    session = await container.sessions_repo.get(left_open)
    session.status = SessionStatus.ANALYZING
    await container.sessions_repo.put(session)
    # 5xx: the app keeps the audio and tries again. A 4xx would lose it.
    assert (await _send(client, wav_bytes, left_open, seq=1)).status_code == 503


async def test_one_the_phone_ended_stays_ended(client, container, wav_bytes) -> None:
    session_id = await open_session(client)
    first = str(uuid.uuid4())
    await _send(client, wav_bytes, session_id, first)
    await client.post(f"/v1/sessions/{session_id}/close")
    await container.pipeline.drain()
    assert (await _send(client, wav_bytes, session_id, seq=1)).status_code == 409
    # But a repeat of what it already has is "I have it", not a refusal.
    again = await _send(client, wav_bytes, session_id, first)
    assert again.status_code == 202 and again.json()["duplicate"] is True
