"""Groq hosted Whisper driver.

Uses Groq's OpenAI-compatible audio transcriptions endpoint with
`whisper-large-v3-turbo`. Free tier at time of writing: 20 req/min,
2000 req/day, 7200 audio-seconds/hour, 25MB max request — which is why
ingest caps a segment at 20MB.
"""

from __future__ import annotations

import httpx

from app.core.errors import TranscriptionError
from app.core.logging import get_logger, log_event
from app.services import usage
from app.models.domain import TranscriptSpan
from app.services.transcription.base import TranscriptionResult

logger = get_logger(__name__)

#: Status codes worth retrying: rate limit and transient upstream failures.
RETRYABLE_STATUS = frozenset({408, 409, 425, 429, 500, 502, 503, 504})


class GroqTranscriptionDriver:
    name = "groq"

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "whisper-large-v3",
        base_url: str = "https://api.groq.com/openai/v1",
        timeout_s: float = 120.0,
        translate: bool = True,
        language: str = "en",
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._base_url = base_url.rstrip("/")
        self._timeout_s = timeout_s
        # Which of Whisper's two tasks to ask for. See `TranscriptionMode` in
        # config.py for the measurements behind the default.
        self._translate = translate
        # The spoken language, for the transcription task only. Translation
        # takes no language: its output language is always English, and
        # sending one is what makes Whisper guess - badly.
        self._language = language
        # Test seam: lets the wire-format tests point this driver at a stub
        # without a network call. Production always leaves it None.
        self._transport = transport

    @property
    def _endpoint(self) -> str:
        """Which of Whisper's two tasks this driver asks for.

        `/audio/translations` renders any spoken language as English;
        `/audio/transcriptions` keeps the language it heard. They are separate
        endpoints rather than a parameter, so the choice is made here.
        """
        return "translations" if self._translate else "transcriptions"

    async def transcribe(
        self,
        audio: bytes,
        *,
        filename: str,
        language: str | None = None,
        vocabulary: tuple[str, ...] = (),
    ) -> TranscriptionResult:
        if not self._api_key:
            raise TranscriptionError(
                "GROQ_API_KEY is not set", retryable=False
            )

        data: dict[str, str] = {
            "model": self._model,
            # verbose_json gives us segment timestamps, which the app needs to
            # jump from an extracted quote back to the audio position. It also
            # carries the decoding statistics `confidence.py` judges.
            "response_format": "verbose_json",
            # Greedy decoding: ask for the most likely tokens rather than
            # sampled ones, and let the server's own fallback climb only on a
            # failed decode.
            #
            # This does NOT make the output reproducible. Measured on
            # 2026-12-15: the same segment sent twice with this exact request
            # came back as "Hello what's up How are you all" and "Hello,
            # Whatsup, How are you guys?". A capture receipt can promise what
            # audio we held and what we asked for, not that re-running gives
            # the same words back.
            "temperature": "0",
        }
        if not self._translate:
            # Only the transcription task takes a language, and it always
            # gets one: `language=None` is the auto-detection that read
            # Hindi as Urdu. The caller may override per request; the
            # configured language is the floor, never absent.
            data["language"] = language or self._language

        try:
            async with httpx.AsyncClient(
                timeout=self._timeout_s, transport=self._transport
            ) as client:
                response = await client.post(
                    f"{self._base_url}/audio/{self._endpoint}",
                    headers={"Authorization": f"Bearer {self._api_key}"},
                    files={"file": (filename, audio, "application/octet-stream")},
                    data=data,
                )
        except httpx.TimeoutException as exc:
            raise TranscriptionError(
                f"Groq request timed out after {self._timeout_s}s"
            ) from exc
        except httpx.HTTPError as exc:
            raise TranscriptionError(f"Groq request failed: {exc}") from exc

        if response.status_code != httpx.codes.OK:
            retryable = response.status_code in RETRYABLE_STATUS
            # Body may contain a provider error message, but never audio or
            # transcript content, so it is safe to surface.
            detail = response.text[:500]
            log_event(
                logger,
                "transcription.groq.error",
                status=response.status_code,
                retryable=retryable,
            )
            raise TranscriptionError(
                f"Groq returned {response.status_code}: {detail}",
                retryable=retryable,
            )

        result = self._parse(response.json())
        await usage.meter.record(
            provider="groq", model=self._model, kind="transcription",
            audio_seconds=float(response.json().get("duration") or result.duration_s or 0.0),
        )
        return result

    @staticmethod
    def _number(item: dict, field: str) -> float | None:
        """One of Whisper's decoding statistics, if it sent a usable one.

        A provider that omits the field, or sends null or something that is
        not a number, means no judgement rather than a bad one - see
        `confidence.py` on why absent statistics never reject a span.
        """
        value = item.get(field)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        return float(value)

    def _parse(self, payload: dict) -> TranscriptionResult:
        spans = [
            TranscriptSpan(
                start_s=float(item.get("start", 0.0)),
                end_s=float(item.get("end", 0.0)),
                text=str(item.get("text", "")).strip(),
                # What the model said about the window this line came from.
                # Whisper reports these per decode window, so neighbouring
                # spans share them; `confidence.py` reads them.
                no_speech_prob=self._number(item, "no_speech_prob"),
                avg_logprob=self._number(item, "avg_logprob"),
                compression_ratio=self._number(item, "compression_ratio"),
            )
            for item in payload.get("segments") or []
            if str(item.get("text", "")).strip()
        ]
        duration = payload.get("duration")
        return TranscriptionResult(
            text=str(payload.get("text", "")).strip(),
            language=payload.get("language"),
            duration_s=float(duration) if duration is not None else None,
            spans=spans,
            provider=self.name,
            model=self._model,
        )

    async def readiness(self) -> tuple[bool, str]:
        if not self._api_key:
            return False, "GROQ_API_KEY is not set"
        task = "translate" if self._translate else f"transcribe:{self._language}"
        return True, f"groq:{self._model} ({task})"
