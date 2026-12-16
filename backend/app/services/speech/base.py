"""What a speech driver is, and how an answer is cut into speakable parts."""

from __future__ import annotations

import io
import re
import wave
from typing import Protocol, runtime_checkable

from pydantic import BaseModel

#: Orpheus on Groq takes at most 200 characters a request. Gemini takes far
#: more, but parts this size also mean the first one is heard sooner: the
#: app plays part one while part two is being made.
PART_CHARS = 200

_SENTENCE_END = re.compile(r"(?<=[.!?।])\s+")
_CLAUSE_END = re.compile(r"(?<=[,;:—])\s+")
_DEVANAGARI = re.compile(r"[ऀ-ॿ]")


class SpeechResult(BaseModel):
    audio: bytes
    mime_type: str = "audio/wav"
    provider: str
    model: str
    voice: str


@runtime_checkable
class SpeechDriver(Protocol):
    name: str

    async def synthesize(self, text: str) -> SpeechResult:
        """Raises `SpeechError`; `retryable` says whether trying later helps."""
        ...

    async def readiness(self) -> tuple[bool, str]:
        """`(ready, detail)` for the health endpoint. Must not raise."""
        ...


def has_devanagari(text: str) -> bool:
    return bool(_DEVANAGARI.search(text))


def speech_parts(text: str, limit: int = PART_CHARS) -> list[str]:
    """Sentences grouped into parts of at most `limit` characters.

    Never cuts inside a word. A sentence longer than the limit is cut at its
    clauses, then at its last space before the limit.
    """
    text = " ".join(text.split())
    if not text:
        return []
    pieces: list[str] = []
    for sentence in _SENTENCE_END.split(text):
        if len(sentence) <= limit:
            pieces.append(sentence)
            continue
        for clause in _CLAUSE_END.split(sentence):
            while len(clause) > limit:
                cut = clause.rfind(" ", 0, limit)
                cut = cut if cut > 0 else limit
                pieces.append(clause[:cut])
                clause = clause[cut:].strip()
            if clause:
                pieces.append(clause)
    parts: list[str] = []
    for piece in pieces:
        if parts and len(parts[-1]) + 1 + len(piece) <= limit:
            parts[-1] += " " + piece
        else:
            parts.append(piece)
    return parts


def pcm_to_wav(pcm: bytes, *, rate: int = 24000) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(pcm)
    return buffer.getvalue()
