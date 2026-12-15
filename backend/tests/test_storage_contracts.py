"""The storage contracts of §E3-E5, locked down.

Three of item 10's four sub-items turned out to be satisfied already. These
tests exist so they stay satisfied: each one is a bug we would otherwise ship,
and none of them is currently present.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from httpx import AsyncClient

from app.container import Container
from app.core.time_utils import utc_now
from app.models.dto import TaskResponse
from app.models.tasks import Task

RECORDED = datetime(2026, 11, 19, 9, 0, tzinfo=UTC)


# --- E3: server-only fields never reach the wire -----------------------------


def test_the_identity_key_is_not_on_the_client_model() -> None:
    """`dedupe_key` is how the server decides two items are one thing. A
    client that could read it would start depending on its shape, and it is
    ours to change."""
    assert "dedupe_key" in Task.model_fields
    assert "dedupe_key" not in TaskResponse.model_fields


def test_the_evidence_fields_are_deliberately_on_the_wire() -> None:
    """The converse, and the more interesting half: an attribution the user
    cannot interrogate is one they have to take on trust, and that is the
    claim the whole product rests on."""
    assert "owner_evidence" in TaskResponse.model_fields
    assert "owner_candidates" in TaskResponse.model_fields


async def test_a_task_response_carries_no_internal_key(
    client: AsyncClient,
) -> None:
    response = await client.get("/v1/tasks", params={"user_id": "dev-user"})
    assert response.status_code == 200
    for task in response.json()["tasks"]:
        assert "dedupe_key" not in task


# --- E4: upload completion does not extend a recording -----------------------


async def test_a_late_upload_keeps_its_recorded_time(
    client: AsyncClient, container: Container
) -> None:
    """Their rule, and ours by construction: `ingest_segment` stores the
    client's `started_at`, never the arrival time. A segment that sat in the
    outbox for an hour describes when it was recorded.
    """
    opened = await client.post(
        "/v1/sessions",
        json={"tz": "Asia/Kolkata", "started_at": RECORDED.isoformat()},
        params={"user_id": "dev-user"},
    )
    session_id = opened.json()["id"]

    recorded_at = RECORDED + timedelta(minutes=5)
    await client.post(
        "/v1/ingest/audio",
        data={
            "segment_id": str(uuid.uuid4()),
            "session_id": session_id,
            "seq": "0",
            "started_at": recorded_at.isoformat(),
            "duration_s": "45.0",
        },
        files={"file": ("seg0.wav", b"0" * 4096, "audio/wav")},
        params={"user_id": "dev-user"},
    )

    segments = await container.segments_repo.list(session_id=session_id)
    assert len(segments) == 1
    assert segments[0].started_at == recorded_at
    # And emphatically not "whenever the upload landed".
    assert segments[0].started_at < utc_now()


# --- E5: a later-arriving earlier chunk still lands in order ------------------


async def test_segments_are_ordered_by_recording_not_arrival(
    client: AsyncClient, container: Container
) -> None:
    """Our Android queue uploads out of order after a dropout. The transcript
    is assembled in `seq` order, so a chunk that arrives second but was
    recorded first reads first."""
    opened = await client.post(
        "/v1/sessions",
        json={"tz": "Asia/Kolkata", "started_at": RECORDED.isoformat()},
        params={"user_id": "dev-user"},
    )
    session_id = opened.json()["id"]

    # Upload seq 1 before seq 0, which is what a retried outbox does.
    for seq in (1, 0):
        await client.post(
            "/v1/ingest/audio",
            data={
                "segment_id": str(uuid.uuid4()),
                "session_id": session_id,
                "seq": str(seq),
                "started_at": (RECORDED + timedelta(seconds=45 * seq)).isoformat(),
                "duration_s": "45.0",
            },
            files={"file": (f"seg{seq}.wav", b"0" * 4096, "audio/wav")},
            params={"user_id": "dev-user"},
        )

    await client.post(f"/v1/sessions/{session_id}/close", params={"user_id": "dev-user"})
    await container.pipeline.drain()

    stored = sorted(
        await container.segments_repo.list(session_id=session_id),
        key=lambda s: s.seq,
    )
    assert [s.seq for s in stored] == [0, 1]
    assert stored[0].started_at < stored[1].started_at
