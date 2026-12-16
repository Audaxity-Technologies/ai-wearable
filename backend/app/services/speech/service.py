"""Spoken answers, held in memory just long enough to be played.

The app asks for a part to be spoken (POST, the text in the body), gets an
opaque id, and the player streams `GET /v1/speech/{id}` - so no answer text,
which is about the person's own life, ever sits in a URL or an access log.

The audio is kept in memory only, per user, for ten minutes or until 64
newer parts push it out: long enough for "play again", never written to disk.
The same text in the same voice is made once: replaying is free.
"""

from __future__ import annotations

import hashlib
import secrets
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass

from app.core.errors import SpeechError
from app.core.logging import get_logger, log_event
from app.services.speech.base import PART_CHARS, SpeechDriver, SpeechResult

logger = get_logger(__name__)

KEEP_S = 600.0
KEEP_PARTS = 64


@dataclass
class _Held:
    user_id: str
    result: SpeechResult
    made_at: float
    digest: str


class SpeechService:
    def __init__(
        self, driver: SpeechDriver | None, *, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._driver = driver
        self._clock = clock
        self._held: OrderedDict[str, _Held] = OrderedDict()

    @property
    def available(self) -> bool:
        return self._driver is not None

    async def speak(self, text: str, *, user_id: str) -> tuple[str, SpeechResult]:
        """Returns `(id, result)`. One part at a time: at most PART_CHARS."""
        text = " ".join(text.split())
        if not text:
            raise ValueError("Nothing to say")
        if len(text) > PART_CHARS:
            raise ValueError(f"Speak at most {PART_CHARS} characters at a time")
        if self._driver is None:
            raise SpeechError("Speech is turned off", retryable=False)
        self._expire()
        digest = hashlib.sha256(f"{user_id}|{text}".encode()).hexdigest()
        for speech_id, held in self._held.items():
            if held.digest == digest:
                self._held.move_to_end(speech_id)
                return speech_id, held.result

        started = self._clock()
        result = await self._driver.synthesize(text)
        speech_id = secrets.token_urlsafe(18)
        self._held[speech_id] = _Held(user_id, result, self._clock(), digest)
        while len(self._held) > KEEP_PARTS:
            self._held.popitem(last=False)
        log_event(
            logger, "speech.spoken", provider=result.provider, model=result.model,
            chars=len(text), bytes=len(result.audio),
            ms=round((self._clock() - started) * 1000),
        )
        return speech_id, result

    def audio(self, speech_id: str, *, user_id: str) -> SpeechResult | None:
        self._expire()
        held = self._held.get(speech_id)
        if held is None or held.user_id != user_id:
            return None
        return held.result

    async def readiness(self) -> tuple[bool, str]:
        if self._driver is None:
            return False, "speech is turned off"
        return await self._driver.readiness()

    def _expire(self) -> None:
        cutoff = self._clock() - KEEP_S
        for speech_id in [k for k, v in self._held.items() if v.made_at < cutoff]:
            del self._held[speech_id]
