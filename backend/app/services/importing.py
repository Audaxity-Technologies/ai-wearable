"""Bring in a recording made elsewhere: a phone call, a voice note, a file.

The phone's own call recorder (or any app) leaves one long file, usually
m4a, mp3, amr, ogg or wav. Everything after ingest expects 45-second
segments, so the file is decoded here and cut into the same pieces a live
recording produces, each with the loudness measures the speech gate reads.
From there an imported call is a conversation like any other: transcribed,
summarised, searchable, with its promises tracked.

Decoding streams to disk, a piece at a time: an hour of 16 kHz mono is
115 MB as raw samples, which a small server cannot hold at once.
"""

from __future__ import annotations

import datetime as dt
import io
import tempfile
import uuid
import wave
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from app.core.errors import ValidationError
from app.core.logging import get_logger, log_event

logger = get_logger(__name__)

RATE = 16_000
PIECE_S = 45
#: The longest recording accepted in one import.
MAX_IMPORT_S = 4 * 60 * 60
#: A 10 ms window counts as sound above this RMS (int16 scale, about -40 dBFS).
SOUND_RMS = 330.0


@dataclass(frozen=True)
class Piece:
    path: Path
    offset_s: float
    duration_s: float
    peak: int
    speech_ms: int


def _measure(samples: np.ndarray) -> tuple[int, int]:
    """(peak, milliseconds of sound) for int16 samples."""
    if samples.size == 0:
        return 0, 0
    peak = int(np.abs(samples.astype(np.int32)).max())
    window = RATE // 100
    usable = samples[: samples.size - samples.size % window].astype(np.float32)
    if usable.size == 0:
        return peak, 0
    rms = np.sqrt((usable.reshape(-1, window) ** 2).mean(axis=1))
    return peak, int((rms > SOUND_RMS).sum()) * 10


def _wav(samples: np.ndarray) -> bytes:
    out = io.BytesIO()
    with wave.open(out, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(RATE)
        handle.writeframes(samples.astype(np.int16).tobytes())
    return out.getvalue()


def _samples(source: Path) -> Iterator[np.ndarray]:
    import av  # noqa: PLC0415 - bundled with the voice extra, loaded on use

    try:
        container = av.open(str(source))
    except Exception as exc:  # noqa: BLE001 - any decode failure is the file's
        raise ValidationError("That file could not be read as audio.") from exc
    with container:
        stream = next((s for s in container.streams if s.type == "audio"), None)
        if stream is None:
            raise ValidationError("That file has no audio in it.")
        resampler = av.AudioResampler(format="s16", layout="mono", rate=RATE)
        for frame in container.decode(stream):
            for out in resampler.resample(frame):
                yield out.to_ndarray().reshape(-1)
        for out in resampler.resample(None):
            yield out.to_ndarray().reshape(-1)


def split(source: Path, folder: Path) -> list[Piece]:
    """Cut an audio file into 45 s WAV pieces in `folder`. Blocking."""
    size = RATE * PIECE_S
    pieces: list[Piece] = []
    buffer = np.zeros(0, dtype=np.int16)
    total = 0

    def flush(samples: np.ndarray) -> None:
        peak, speech_ms = _measure(samples)
        path = folder / f"{len(pieces):05d}.wav"
        path.write_bytes(_wav(samples))
        pieces.append(
            Piece(
                path=path,
                offset_s=len(pieces) * PIECE_S,
                duration_s=samples.size / RATE,
                peak=peak,
                speech_ms=speech_ms,
            )
        )

    for chunk in _samples(source):
        total += chunk.size
        if total > MAX_IMPORT_S * RATE:
            raise ValidationError("That recording is longer than 4 hours.")
        buffer = np.concatenate([buffer, chunk.astype(np.int16)])
        while buffer.size >= size:
            flush(buffer[:size])
            buffer = buffer[size:]
    # A tail under a second is noise from the cut, not part of the call.
    if buffer.size >= RATE:
        flush(buffer)
    if not pieces:
        raise ValidationError("That recording has no sound in it.")
    return pieces


async def import_recording(
    sessions,  # SessionService
    *,
    audio_path: Path,
    user_id: str,
    tz: str,
    started_at: dt.datetime | None,
    title: str | None,
    source: str = "import",
    ended_at: dt.datetime | None = None,
):
    """Open a conversation, fill it from the file, close it. Returns the session."""
    import asyncio  # noqa: PLC0415

    with tempfile.TemporaryDirectory(prefix="audaxity-import-") as folder:
        pieces = await asyncio.to_thread(split, audio_path, Path(folder))
        if started_at is None and ended_at is not None:
            # A recorder's file is last written when the call ends.
            started_at = ended_at - dt.timedelta(seconds=sum(p.duration_s for p in pieces))
        session = await sessions.open_session(
            tz=tz, started_at=started_at, title=title, user_id=user_id
        )
        start = session.started_at
        for seq, piece in enumerate(pieces):
            await sessions.ingest_segment(
                segment_id=str(uuid.uuid4()),
                session_id=session.id,
                seq=seq,
                started_at=start + dt.timedelta(seconds=piece.offset_s),
                duration_s=piece.duration_s,
                mime_type="audio/wav",
                audio=piece.path.read_bytes(),
                source=source,
                peak=piece.peak,
                speech_ms=piece.speech_ms,
                user_id=user_id,
            )
        closed = await sessions.close_session(session.id, user_id=user_id)
    log_event(
        logger,
        "session.imported",
        session_id=closed.id,
        pieces=len(pieces),
        seconds=round(sum(p.duration_s for p in pieces)),
        source=source,
    )
    return closed
