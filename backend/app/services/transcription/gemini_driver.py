"""Transcription through Gemini Transcribe 1.

Whisper has one weakness this product cannot design around: it decodes a
window as *one* language. Given Hindi-English speech it must choose, and
every choice is wrong somewhere - `language=hi` writes the English words in
Devanagari, `language=en` loses the Hindi wording, and auto-detection read
this project's own recordings as Urdu. `translate` mode is the best of them
and is what `groq_driver.py` defaults to, but it is a workaround: it buys
legible English by discarding the fact that two languages were spoken.

Google's docs state that `gemini-transcribe-1` "switches between languages
dynamically when speakers code-switch". That is the actual shape of the
problem rather than a way around it, which is why this driver exists.

## What it costs, and what it buys

About $0.19 per audio hour against $0.111 for `whisper-large-v3`. In return,
two things Whisper does not offer at any price:

- **Code-switching**, above.
- **A custom vocabulary** of up to 1,000 terms. Whisper's `prompt` is a
  continuation prompt, not a term list, and feeding it names measurably made
  Hindi decoding *worse* on this project's audio - see
  `docs/STT_LANGUAGE_DECISION.md`. `custom_vocabulary` is a real term list,
  and this product already knows the terms: every `Person` name and project
  name in the user's own ledger.

Diarization (up to 8 speakers, recordings under 15 minutes) is documented and
deliberately not requested here. Speaker labels would not survive our segment
boundaries - `spk:0` in one 45-second segment is not `spk:0` in the next -
so asking for them would produce attribution we cannot honestly join up.
Doing that properly means diarizing a whole session, which is a change to how
audio is stored, not a parameter on this call.

## Two requests, not one

The API takes audio by URI, not inline: the documented path is a resumable
upload to the Files API, then an interaction referencing the returned URI.
So every segment is two round trips, and the first one can succeed while the
second fails. Uploaded files expire after 48 hours on Google's side, which is
their retention, not ours - we do not delete them, and that is worth knowing
before choosing this provider.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

from app.core.errors import TranscriptionError
from app.core.logging import log_event
from app.services import usage
from app.models.domain import TranscriptSpan
from app.services.transcription.base import TranscriptionResult

logger = logging.getLogger(__name__)

#: A silence this long between words starts a new span.
PAUSE_SPLIT_S = 0.7

#: Status codes worth retrying: rate limit and transient upstream failures.
RETRYABLE_STATUS = frozenset({408, 409, 425, 429, 500, 502, 503, 504})

#: The documented ceiling on `custom_vocabulary`.
MAX_VOCABULARY = 1_000

#: Audio MIME types the model documents. `audio/mp4` is **not** among them;
#: an `.m4a` segment must be sent as `audio/m4a`, which is what the mobile
#: client already records and labels.
_MIME_BY_EXTENSION = {
    "m4a": "audio/m4a",
    "wav": "audio/wav",
    "mp3": "audio/mp3",
    "flac": "audio/flac",
    "ogg": "audio/ogg",
    "aac": "audio/aac",
    "webm": "audio/webm",
    "opus": "audio/opus",
}


def mime_for(filename: str) -> str:
    """The documented MIME type for a segment filename.

    Falls back to `audio/m4a`, the format this product's Android capture
    actually produces, rather than guessing from the extension alone.
    """
    extension = filename.rsplit(".", 1)[-1].lower() if "." in filename else ""
    return _MIME_BY_EXTENSION.get(extension, "audio/m4a")


class GeminiTranscriptionDriver:
    name = "gemini"

    def __init__(
        self,
        *,
        api_key: str,
        model: str = "gemini-transcribe-1",
        base_url: str = "https://generativelanguage.googleapis.com",
        timeout_s: float = 180.0,
        language_codes: tuple[str, ...] = (),
        vocabulary: tuple[str, ...] = (),
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._base_url = base_url.rstrip("/")
        self._timeout_s = timeout_s
        # Empty means auto-detect, which for THIS model is the point: its
        # language detection is what does the code-switching. Whisper's
        # auto-detection had to be disabled; do not copy that reflex here.
        self._language_codes = language_codes
        self._vocabulary = vocabulary[:MAX_VOCABULARY]
        # Test seam, as in the Groq driver. Production leaves it None.
        self._transport = transport

    @property
    def _headers(self) -> dict[str, str]:
        return {"x-goog-api-key": self._api_key}

    def _client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=self._timeout_s, transport=self._transport
        )

    @staticmethod
    def _fail(response: httpx.Response, what: str) -> TranscriptionError:
        retryable = response.status_code in RETRYABLE_STATUS
        log_event(
            logger,
            "transcription.gemini.error",
            stage=what,
            status=response.status_code,
            retryable=retryable,
        )
        # The body carries a provider error message, never audio or
        # transcript content, so it is safe to surface.
        return TranscriptionError(
            f"Gemini {what} returned {response.status_code}: "
            f"{response.text[:500]}",
            retryable=retryable,
        )

    async def _upload(
        self, client: httpx.AsyncClient, audio: bytes, *, filename: str
    ) -> str:
        """Put the bytes on the Files API and return the URI to reference."""
        mime = mime_for(filename)
        start = await client.post(
            f"{self._base_url}/upload/v1beta/files",
            headers={
                **self._headers,
                "X-Goog-Upload-Protocol": "resumable",
                "X-Goog-Upload-Command": "start",
                "X-Goog-Upload-Header-Content-Length": str(len(audio)),
                "X-Goog-Upload-Header-Content-Type": mime,
                "Content-Type": "application/json",
            },
            json={"file": {"display_name": filename}},
        )
        if start.status_code != httpx.codes.OK:
            raise self._fail(start, "upload start")

        target = start.headers.get("x-goog-upload-url")
        if not target:
            raise TranscriptionError(
                "Gemini upload start returned no upload URL", retryable=True
            )

        finish = await client.post(
            target,
            headers={
                **self._headers,
                "Content-Length": str(len(audio)),
                "X-Goog-Upload-Offset": "0",
                "X-Goog-Upload-Command": "upload, finalize",
            },
            content=audio,
        )
        if finish.status_code != httpx.codes.OK:
            raise self._fail(finish, "upload finalize")

        uri = (finish.json().get("file") or {}).get("uri")
        if not uri:
            raise TranscriptionError(
                "Gemini upload returned no file URI", retryable=True
            )
        return str(uri)

    def _transcription_config(
        self, extra: tuple[str, ...] = ()
    ) -> dict[str, Any]:
        config: dict[str, Any] = {
            # Verbatim is required for timestamps; `smart` mode cannot carry
            # them, and this product needs a quote to point back at an audio
            # position.
            "mode": {"type": "verbatim", "timestamp_granularities": ["word"]}
        }
        if self._language_codes:
            config["language_codes"] = list(self._language_codes)
        # This conversation's and this user's names first, then any fixed
        # terms from settings, capped at the documented limit.
        terms = list(dict.fromkeys([*extra, *self._vocabulary]))[:MAX_VOCABULARY]
        if terms:
            config["custom_vocabulary"] = terms
        return config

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
                "GEMINI_API_KEY is not set", retryable=False
            )

        try:
            async with self._client() as client:
                uri = await self._upload(client, audio, filename=filename)
                response = await client.post(
                    f"{self._base_url}/v1beta/interactions",
                    headers={**self._headers, "Content-Type": "application/json"},
                    json={
                        "model": self._model,
                        "input": [
                            {
                                "type": "audio",
                                "uri": uri,
                                "mime_type": mime_for(filename),
                            }
                        ],
                        "generation_config": {
                            "transcription_config": self._transcription_config(
                                vocabulary
                            )
                        },
                    },
                )
        except httpx.TimeoutException as exc:
            raise TranscriptionError(
                f"Gemini request timed out after {self._timeout_s}s"
            ) from exc
        except httpx.HTTPError as exc:
            raise TranscriptionError(f"Gemini request failed: {exc}") from exc

        if response.status_code != httpx.codes.OK:
            raise self._fail(response, "interaction")

        body = response.json()
        result = self._parse(body)
        seconds = float(result.duration_s or 0.0)
        tokens_in, tokens_out = usage.interaction_tokens(body)
        await usage.meter.record(
            provider="gemini", model=self._model, kind="transcription",
            # Audio is about 32 tokens a second when the response does not
            # say; the transcript about one token per 4 characters.
            input_tokens=tokens_in or int(seconds * 32),
            output_tokens=tokens_out or len(result.text or "") // 4,
            audio_seconds=seconds,
        )
        return result

    @staticmethod
    def _seconds(value: Any) -> float | None:
        """An offset like "1.100s" as a number of seconds."""
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return float(value)
        if not isinstance(value, str) or not value.endswith("s"):
            return None
        try:
            return float(value[:-1])
        except ValueError:
            return None

    def _parse(self, payload: dict) -> TranscriptionResult:
        """Text and word spans out of an interaction response.

        The transcript is at `steps[0].content[0].text`, with word detail in
        that content's `annotations`. Each annotation of type `word_info`
        carries `text`, `start_offset`, `end_offset` and `language_code`.

        Words are grouped back into spans by the language they were tagged
        with, and split again at a pause of `PAUSE_SPLIT_S` or more, which is this model's distinctive output: a code-switched
        sentence arrives as runs of Hindi and English, and keeping the run
        boundaries preserves what was actually spoken in each. Grouping by
        anything finer would store one span per word.
        """
        steps = payload.get("steps") or []
        content = (steps[0].get("content") if steps else None) or []
        first = content[0] if content else {}
        text = str(first.get("text") or "").strip()

        spans: list[TranscriptSpan] = []
        languages: list[str] = []
        current: dict[str, Any] | None = None
        for note in first.get("annotations") or []:
            if note.get("type") != "word_info":
                continue
            word = str(note.get("text") or "").strip()
            if not word:
                continue
            code = str(note.get("language_code") or "")
            if code and code not in languages:
                languages.append(code)
            start = self._seconds(note.get("start_offset"))
            end = self._seconds(note.get("end_offset"))
            # A pause is where one speaker usually stops and the next
            # starts, and a span is what voice recognition labels: keeping
            # two voices out of one span is worth more than long spans.
            paused = (
                current is not None
                and start is not None
                and start - current["end"] >= PAUSE_SPLIT_S
            )
            if current is not None and current["code"] == code and not paused:
                current["words"].append(word)
                if end is not None:
                    current["end"] = end
                continue
            if current is not None:
                spans.append(
                    TranscriptSpan(
                        start_s=current["start"],
                        end_s=current["end"],
                        text=" ".join(current["words"]),
                    )
                )
            current = {
                "code": code,
                "words": [word],
                "start": start if start is not None else 0.0,
                "end": end if end is not None else (start or 0.0),
            }
        if current is not None:
            spans.append(
                TranscriptSpan(
                    start_s=current["start"],
                    end_s=current["end"],
                    text=" ".join(current["words"]),
                )
            )

        return TranscriptionResult(
            # Several languages is the normal case for this model, so they
            # are reported together rather than one winning.
            text=text,
            language="+".join(languages) if languages else None,
            duration_s=spans[-1].end_s if spans else None,
            spans=spans,
            provider=self.name,
            model=self._model,
        )

    async def readiness(self) -> tuple[bool, str]:
        if not self._api_key:
            return False, "GEMINI_API_KEY is not set"
        return True, f"gemini:{self._model}"
