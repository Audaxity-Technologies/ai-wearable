"""P5: answers read aloud, and questions asked aloud."""

from __future__ import annotations

import base64
import io
import json
import wave

import httpx
import pytest
from httpx import AsyncClient

from app.config import Settings
from app.container import Container
from app.core.errors import SpeechError
from app.services.fallback import FallbackSpeechDriver
from app.services.speech.base import PART_CHARS, speech_parts
from app.services.speech.factory import build_speech_driver
from app.services.speech.fake_driver import FakeSpeechDriver
from app.services.speech.gemini_driver import GeminiSpeechDriver
from app.services.speech.groq_driver import GroqSpeechDriver
from app.services.speech.service import KEEP_S, SpeechService

ANSWER = (
    "In February you paid FrameWorks the full amount upfront, and it came two weeks late. "
    "You said: never pay an agency a hundred percent upfront. "
    "So I'd pay in milestones this time, and keep the last part until delivery."
)


# --- cutting an answer into speakable parts ------------------------------------


def test_parts_end_at_sentences_and_fit_the_limit() -> None:
    parts = speech_parts(ANSWER * 3)
    assert all(len(p) <= PART_CHARS for p in parts)
    assert all(p.endswith((".", "!", "?")) for p in parts)
    assert " ".join(parts) == " ".join((ANSWER * 3).split())


def test_a_long_sentence_is_cut_at_clauses_then_words_never_inside_one() -> None:
    sentence = ", ".join(["the supplier was late again"] * 20) + "."
    parts = speech_parts(sentence)
    assert all(len(p) <= PART_CHARS for p in parts)
    assert {w for p in parts for w in p.replace(",", "").replace(".", "").split()} == {
        "the", "supplier", "was", "late", "again"}


def test_hindi_sentences_split_on_the_danda() -> None:
    text = "आपने पिछली बार पूरा पैसा पहले दे दिया था। " * 8
    parts = speech_parts(text)
    assert len(parts) > 1 and all(p.endswith("।") for p in parts)


def test_nothing_to_say_is_no_parts() -> None:
    assert speech_parts("   ") == []


# --- drivers -------------------------------------------------------------------


def _transport(handler):
    return httpx.MockTransport(handler)


async def test_gemini_speaks_in_the_chosen_voice_and_returns_wav() -> None:
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["key"] = request.headers.get("x-goog-api-key")
        seen["body"] = json.loads(request.content)
        pcm = b"\x01\x00" * 2400
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"inlineData": {
            "mimeType": "audio/L16;codec=pcm;rate=24000",
            "data": base64.b64encode(pcm).decode()}}]}}]})

    driver = GeminiSpeechDriver(api_key="k", voice="Kore", transport=_transport(handler))
    result = await driver.synthesize("Pay in milestones.")
    assert seen["url"].endswith("/models/gemini-3.8-flash-tts:generateContent")
    assert "key=" not in seen["url"] and seen["key"] == "k"
    config = seen["body"]["generationConfig"]
    assert config["responseModalities"] == ["AUDIO"]
    assert config["speechConfig"]["voiceConfig"]["prebuiltVoiceConfig"]["voiceName"] == "Kore"
    # The text alone: an instruction in it was read out before every answer.
    assert seen["body"]["contents"][0]["parts"] == [{"text": "Pay in milestones."}]
    assert config["speechConfig"]["languageCode"] == "en-IN"
    with wave.open(io.BytesIO(result.audio)) as wav:
        assert (wav.getframerate(), wav.getnchannels(), wav.getnframes()) == (24000, 1, 2400)


async def test_groq_orpheus_is_asked_for_wav() -> None:
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, content=b"RIFF....WAVE")

    driver = GroqSpeechDriver(api_key="k", transport=_transport(handler))
    result = await driver.synthesize("Pay in milestones.")
    assert seen["url"].endswith("/audio/speech")
    assert seen["body"] == {"model": "canopylabs/orpheus-v1-english", "voice": "hannah",
                            "input": "Pay in milestones.", "response_format": "wav"}
    assert result.audio == b"RIFF....WAVE"


async def test_orpheus_refuses_hindi_script_without_calling_groq() -> None:
    def handler(request: httpx.Request) -> httpx.Response:  # pragma: no cover
        raise AssertionError("must not be called")

    driver = GroqSpeechDriver(api_key="k", transport=_transport(handler))
    with pytest.raises(SpeechError, match="does not speak"):
        await driver.synthesize("पूरा पैसा पहले मत दो।")


class Failing:
    def __init__(self, name: str, message: str) -> None:
        self.name, self.message, self.calls = name, message, 0

    async def synthesize(self, text: str):
        self.calls += 1
        raise SpeechError(self.message, retryable=False)

    async def readiness(self):
        return True, self.name


async def test_terms_not_accepted_is_skipped_like_a_missing_key() -> None:
    groq = Failing("groq", 'Groq returned 400: {"code":"model_terms_required"}')
    fake = FakeSpeechDriver()
    result = await FallbackSpeechDriver([groq, fake]).synthesize("Hello there.")
    assert result.provider == "fake"


async def test_gemini_first_then_orpheus() -> None:
    gemini = Failing("gemini", "Gemini returned 503: overloaded")
    fake = FakeSpeechDriver()
    result = await FallbackSpeechDriver([gemini, fake]).synthesize("Hello there.")
    assert result.provider == "fake" and gemini.calls == 1


def test_settings_build_gemini_then_groq_and_none_turns_it_off() -> None:
    chain = build_speech_driver(Settings(speech_provider="gemini", speech_fallbacks=("groq",)))
    assert [d.name for d in chain.drivers] == ["gemini", "groq"]  # type: ignore[union-attr]
    assert build_speech_driver(Settings(speech_provider="none", speech_fallbacks=())) is None


# --- the service ---------------------------------------------------------------


class Clock:
    now = 0.0

    def __call__(self) -> float:
        return self.now


async def test_audio_is_the_speakers_own_and_does_not_outlive_ten_minutes() -> None:
    clock = Clock()
    fake = FakeSpeechDriver()
    service = SpeechService(fake, clock=clock)
    speech_id, _ = await service.speak("Pay in milestones.", user_id="me")

    assert service.audio(speech_id, user_id="me") is not None
    assert service.audio(speech_id, user_id="someone-else") is None

    again, _ = await service.speak("Pay  in milestones.", user_id="me")
    assert again == speech_id and fake.spoken == ["Pay in milestones."]  # made once

    clock.now += KEEP_S + 1
    assert service.audio(speech_id, user_id="me") is None


async def test_too_long_or_empty_is_refused_before_any_provider() -> None:
    fake = FakeSpeechDriver()
    service = SpeechService(fake)
    with pytest.raises(ValueError):
        await service.speak("x" * (PART_CHARS + 1), user_id="me")
    with pytest.raises(ValueError):
        await service.speak("  ", user_id="me")
    assert fake.spoken == []


# --- API -----------------------------------------------------------------------


async def test_speak_then_stream(client: AsyncClient) -> None:
    params = {"user_id": "dev-user"}
    made = await client.post("/v1/speech", params=params, json={"text": "Pay in milestones."})
    assert made.status_code == 200
    body = made.json()
    assert body["provider"] == "fake"

    audio = await client.get(f"/v1/speech/{body['id']}", params=params)
    assert audio.status_code == 200 and audio.headers["content-type"] == "audio/wav"
    assert audio.content.startswith(b"RIFF")

    other = await client.get(f"/v1/speech/{body['id']}", params={"user_id": "someone-else"})
    assert other.status_code == 404


async def test_speak_refuses_more_than_one_part(client: AsyncClient) -> None:
    response = await client.post(
        "/v1/speech", params={"user_id": "dev-user"}, json={"text": "x" * (PART_CHARS + 1)}
    )
    assert response.status_code == 422


async def test_ask_returns_the_answer_in_speakable_parts(client: AsyncClient) -> None:
    response = await client.post(
        "/v1/ask", params={"user_id": "dev-user"},
        json={"question": "Should I learn the guitar?"},
    )
    body = response.json()
    assert body["speech_parts"] == speech_parts(body["answer"]) != []


async def test_ask_by_voice_hears_then_answers(client: AsyncClient, container: Container) -> None:
    response = await client.post(
        "/v1/ask/voice", params={"user_id": "dev-user"},
        files={"file": ("q.m4a", b"fake audio bytes", "audio/m4a")},
        data={"tz": "Asia/Kolkata"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["transcript"]  # what was heard is shown back
    assert body["result"]["question"] == body["transcript"]
    assert body["result"]["speech_parts"]


async def test_ask_by_voice_with_no_audio_is_refused(client: AsyncClient) -> None:
    response = await client.post(
        "/v1/ask/voice", params={"user_id": "dev-user"},
        files={"file": ("q.m4a", b"", "audio/m4a")},
    )
    assert response.status_code == 422


async def test_health_reports_speech(client: AsyncClient) -> None:
    body = (await client.get("/v1/health")).json()
    assert body["speech_ready"] is True and body["speech_detail"] == "fake:fake-tts"
