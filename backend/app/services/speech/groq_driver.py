"""Groq text to speech: Canopy Labs' Orpheus, the fallback voice.

English only, 200 characters a request (which is why answers are spoken in
parts of that size), WAV out, about $22 per million characters. Text with
Hindi script is refused here so the chain moves on, rather than Orpheus
reading Devanagari as noise.

Using it needs the model's terms accepted once, by the Groq organisation's
admin, in the Groq console. Until then Groq answers `model_terms_required`,
which the chain treats like a missing key: skipped, not failed.
"""

from __future__ import annotations

import httpx

from app.core.errors import SpeechError
from app.core.logging import get_logger, log_event
from app.services.speech.base import PART_CHARS, SpeechResult, has_devanagari

logger = get_logger(__name__)

RETRYABLE_STATUS = frozenset({408, 429, 500, 502, 503, 504})
VOICES = ("autumn", "diana", "hannah", "austin", "daniel", "troy")


class GroqSpeechDriver:
    name = "groq"

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "canopylabs/orpheus-v1-english",
        voice: str = "hannah",
        base_url: str = "https://api.groq.com/openai/v1",
        timeout_s: float = 60.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._voice = voice
        self._base_url = base_url.rstrip("/")
        self._timeout_s = timeout_s
        self._transport = transport

    async def synthesize(self, text: str) -> SpeechResult:
        if not self._api_key:
            raise SpeechError("GROQ_API_KEY is not set", retryable=False)
        if has_devanagari(text):
            raise SpeechError("Orpheus does not speak Hindi script", retryable=False)
        if len(text) > PART_CHARS:
            raise SpeechError(f"Orpheus takes at most {PART_CHARS} characters", retryable=False)
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout_s, transport=self._transport
            ) as client:
                response = await client.post(
                    f"{self._base_url}/audio/speech",
                    headers={"Authorization": f"Bearer {self._api_key}"},
                    json={"model": self._model, "voice": self._voice,
                          "input": text, "response_format": "wav"},
                )
        except httpx.TimeoutException as exc:
            raise SpeechError(f"Groq speech timed out after {self._timeout_s}s") from exc
        except httpx.HTTPError as exc:
            raise SpeechError(f"Groq speech request failed: {exc}") from exc

        if response.status_code != httpx.codes.OK:
            retryable = response.status_code in RETRYABLE_STATUS
            log_event(logger, "speech.groq.error", status=response.status_code)
            raise SpeechError(
                f"Groq returned {response.status_code}: {response.text[:500]}",
                retryable=retryable,
            )
        if not response.content:
            raise SpeechError("Groq returned no audio")
        return SpeechResult(
            audio=response.content, provider=self.name, model=self._model, voice=self._voice,
        )

    async def readiness(self) -> tuple[bool, str]:
        if not self._api_key:
            return False, "GROQ_API_KEY is not set"
        return True, f"groq:{self._model} ({self._voice})"
