"""Importing a whole recording (a phone call) as a conversation."""

from __future__ import annotations

import io
import wave

import numpy as np
import pytest
from httpx import AsyncClient

from app.container import Container
from app.services import importing

pytest.importorskip("av")


def call_audio(seconds: float, *, quiet_after: float | None = None) -> bytes:
    """A 8 kHz tone, as a phone call recorder might leave it."""
    rate = 8000
    t = np.arange(int(seconds * rate)) / rate
    samples = (8000 * np.sin(2 * np.pi * 220 * t)).astype(np.int16)
    if quiet_after is not None:
        samples[int(quiet_after * rate):] = 0
    out = io.BytesIO()
    with wave.open(out, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(samples.tobytes())
    return out.getvalue()


def test_split_cuts_45_second_pieces_and_measures_sound(tmp_path):
    source = tmp_path / "call.wav"
    source.write_bytes(call_audio(100, quiet_after=90))
    pieces = importing.split(source, tmp_path)
    assert [round(p.duration_s) for p in pieces] == [45, 45, 10]
    assert pieces[0].speech_ms > 40_000
    assert pieces[2].speech_ms == 0 and pieces[2].peak < 700  # gate: too quiet


def test_split_refuses_what_is_not_audio(tmp_path):
    source = tmp_path / "notes.txt"
    source.write_text("not audio")
    with pytest.raises(Exception, match="could not be read|no audio"):
        importing.split(source, tmp_path)


async def test_import_makes_a_conversation(client: AsyncClient, container: Container):
    response = await client.post(
        "/v1/sessions/import",
        data={"tz": "Asia/Kolkata", "source": "call", "title": "Call with a supplier",
              "started_at": "2026-12-22T10:00:00+05:30"},
        files={"file": ("call.wav", call_audio(60), "audio/wav")},
    )
    assert response.status_code == 201, response.text
    session_id = response.json()["id"]
    await container.pipeline.drain()

    segments = await container.segments_repo.list(session_id=session_id)
    assert len(segments) == 2
    assert {s.source for s in segments} == {"call"}
    session = await container.sessions_repo.get(session_id)
    assert session.title == "Call with a supplier"
    assert session.started_at.isoformat().startswith("2026-12-22T04:30")


async def test_import_dates_a_call_back_from_when_it_ended(
    client: AsyncClient, container: Container
):
    response = await client.post(
        "/v1/sessions/import",
        data={"tz": "Asia/Kolkata", "ended_at": "2026-12-22T10:01:30+00:00"},
        files={"file": ("call.wav", call_audio(90), "audio/wav")},
    )
    assert response.status_code == 201, response.text
    session = await container.sessions_repo.get(response.json()["id"])
    assert session.started_at.isoformat().startswith("2026-12-22T10:00:00")
