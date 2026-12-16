"""Gemini text to speech - the voice the Minutes backend's tutor speaks with.

`gemini-3.8-flash-tts`, because Minutes measured it on 2026-12-13: about 5 s a
request, against a flat ~48 s for the preview model, whose time was queueing
rather than synthesis. It also speaks Hindi and Hinglish, which Orpheus does
not, and follows a short style instruction - which is how the accent is set.

REST over httpx, like the Gemini LLM driver: no SDK to install.
"""

from __future__ import annotations

import base64

import httpx

from app.core.errors import SpeechError
from app.core.logging import get_logger, log_event
from app.services.speech.base import SpeechResult, pcm_to_wav

logger = get_logger(__name__)

RETRYABLE_STATUS = frozenset({408, 429, 500, 502, 503, 504})

#: A curated few of Gemini's voices, as in Minutes: calm ones that suit
#: being told something about your own life.
VOICES = ("Sulafat", "Kore", "Achird", "Charon", "Aoede", "Vindemiatrix", "Iapetus")


class GeminiSpeechDriver:
    name = "gemini"

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "gemini-3.8-flash-tts",
        voice: str = "Sulafat",
        accent: str = "Indian English",
        base_url: str = "https://generativelanguage.googleapis.com/v1beta",
        timeout_s: float = 60.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._voice = voice
        self._accent = accent
        self._base_url = base_url.rstrip("/")
        self._timeout_s = timeout_s
        self._transport = transport

    async def synthesize(self, text: str) -> SpeechResult:
        if not self._api_key:
            raise SpeechError("GEMINI_API_KEY is not set", retryable=False)
        # One short "Say ...:" line. Gemini reads a longer instruction
        # aloud (measured: it spoke the rules), and a chattier one made it
        # add a "hmm" the answer never had.
        instruction = f"Say warmly, in a natural {self._accent} voice:"
        payload = {
            "contents": [{"parts": [{"text": f"{instruction}\n{text}"}]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "voiceConfig": {"prebuiltVoiceConfig": {"voiceName": self._voice}}
                },
            },
        }
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout_s, transport=self._transport
            ) as client:
                response = await client.post(
                    f"{self._base_url}/models/{self._model}:generateContent",
                    headers={"x-goog-api-key": self._api_key},
                    json=payload,
                )
        except httpx.TimeoutException as exc:
            raise SpeechError(f"Gemini speech timed out after {self._timeout_s}s") from exc
        except httpx.HTTPError as exc:
            raise SpeechError(f"Gemini speech request failed: {exc}") from exc

        if response.status_code != httpx.codes.OK:
            retryable = response.status_code in RETRYABLE_STATUS
            log_event(logger, "speech.gemini.error", status=response.status_code)
            raise SpeechError(
                f"Gemini returned {response.status_code}: {response.text[:500]}",
                retryable=retryable,
            )
        try:
            inline = response.json()["candidates"][0]["content"]["parts"][0]["inlineData"]
            pcm = base64.b64decode(inline["data"])
            mime = inline.get("mimeType", "")
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise SpeechError("Unexpected Gemini speech response shape") from exc
        if not pcm:
            raise SpeechError("Gemini returned no audio")
        rate = 24000
        if "rate=" in mime:
            try:
                rate = int(mime.split("rate=")[1].split(";")[0])
            except ValueError:
                pass
        return SpeechResult(
            audio=pcm_to_wav(pcm, rate=rate), provider=self.name,
            model=self._model, voice=self._voice,
        )

    async def readiness(self) -> tuple[bool, str]:
        if not self._api_key:
            return False, "GEMINI_API_KEY is not set"
        return True, f"gemini:{self._model} ({self._voice})"
