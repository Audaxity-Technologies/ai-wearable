"""Gemini first, Groq when Gemini cannot answer."""

from __future__ import annotations

import pytest

from app.config import Settings
from app.core.errors import LLMError, TranscriptionError
from app.services.fallback import (
    DEFAULT_COOLDOWN_S,
    MAX_COOLDOWN_S,
    FallbackLLMDriver,
    FallbackTranscriptionDriver,
    cooldown_for,
)
from app.services.llm.base import LLMResponse
from app.services.llm.factory import build_llm_driver
from app.services.transcription.base import TranscriptionResult
from app.services.transcription.factory import build_transcription_driver


class Scripted:
    """A driver that fails with the given messages, then answers."""

    def __init__(self, name: str, *failures: str, ready: bool = True, retryable: bool = True) -> None:
        self.name = name
        self.failures = list(failures)
        self.calls = 0
        self.ready = ready
        self.retryable = retryable

    def _next(self, error: type[Exception]) -> None:
        self.calls += 1
        if self.failures:
            raise error(self.failures.pop(0), retryable=self.retryable)  # type: ignore[call-arg]

    async def complete_json(self, *, system, user, temperature=0.0, seed=None) -> LLMResponse:
        self._next(LLMError)
        return LLMResponse(text="{}", provider=self.name, model=f"{self.name}-model")

    async def transcribe(self, audio, *, filename, language=None, vocabulary=()) -> TranscriptionResult:
        self._next(TranscriptionError)
        return TranscriptionResult(text=f"from {self.name}", model=self.name)  # type: ignore[call-arg]

    async def readiness(self) -> tuple[bool, str]:
        return self.ready, f"{self.name}:ready" if self.ready else f"{self.name.upper()}_API_KEY is not set"


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


async def test_the_first_provider_answers_when_it_can() -> None:
    gemini, groq = Scripted("gemini"), Scripted("groq")
    response = await FallbackLLMDriver([gemini, groq]).complete_json(system="s", user="u")
    assert response.provider == "gemini" and groq.calls == 0


async def test_groq_answers_when_gemini_is_down() -> None:
    gemini, groq = Scripted("gemini", "Gemini returned 503: overloaded"), Scripted("groq")
    response = await FallbackLLMDriver([gemini, groq]).complete_json(system="s", user="u")
    assert response.provider == "groq"


async def test_no_key_is_skipped_quietly_every_time() -> None:
    gemini = Scripted("gemini", *["GEMINI_API_KEY is not set"] * 3, retryable=False)
    groq = Scripted("groq")
    driver = FallbackLLMDriver([gemini, groq])
    for _ in range(3):
        assert (await driver.complete_json(system="s", user="u")).provider == "groq"


async def test_a_rate_limited_provider_is_left_alone_for_as_long_as_it_says() -> None:
    clock = Clock()
    gemini = Scripted("gemini", "Gemini returned 429: Resource exhausted. Please retry in 30s.")
    groq = Scripted("groq")
    driver = FallbackLLMDriver([gemini, groq], clock=clock)

    assert (await driver.complete_json(system="s", user="u")).provider == "groq"
    clock.now += 10
    assert (await driver.complete_json(system="s", user="u")).provider == "groq"
    assert gemini.calls == 1  # not asked again inside its 30 s

    clock.now += 25
    assert (await driver.complete_json(system="s", user="u")).provider == "gemini"
    ready, detail = await driver.readiness()
    assert ready and "cooling" not in detail


async def test_every_provider_down_is_retryable_if_any_failure_was() -> None:
    gemini = Scripted("gemini", "Gemini returned 400: bad request", retryable=False)
    groq = Scripted("groq", "Groq returned 503: down")
    with pytest.raises(LLMError) as caught:
        await FallbackLLMDriver([gemini, groq]).complete_json(system="s", user="u")
    assert caught.value.retryable
    assert "gemini: Gemini returned 400" in str(caught.value)
    assert "groq: Groq returned 503" in str(caught.value)


async def test_nothing_configured_is_permanent() -> None:
    gemini = Scripted("gemini", "GEMINI_API_KEY is not set", retryable=False)
    groq = Scripted("groq", "GROQ_API_KEY is not set", retryable=False)
    with pytest.raises(LLMError) as caught:
        await FallbackLLMDriver([gemini, groq]).complete_json(system="s", user="u")
    assert not caught.value.retryable


async def test_speech_to_text_falls_back_the_same_way() -> None:
    gemini = Scripted("gemini", "Gemini returned 429: quota exceeded per day")
    groq = Scripted("groq")
    result = await FallbackTranscriptionDriver([gemini, groq]).transcribe(b"x", filename="a.m4a")
    assert result.text == "from groq"


async def test_readiness_names_the_providers_that_can_answer() -> None:
    driver = FallbackLLMDriver([Scripted("gemini", ready=False), Scripted("groq")])
    assert await driver.readiness() == (True, "groq:ready")
    nothing = FallbackLLMDriver([Scripted("gemini", ready=False)])
    assert (await nothing.readiness())[0] is False


@pytest.mark.parametrize(("message", "seconds"), [
    ("Rate limit reached on tokens per minute (TPM). Please try again in 5m24.192s.", 324.192),
    ("Rate limit reached on tokens per minute (TPM). Please try again in 950ms.", 1.0),
    ('429 RESOURCE_EXHAUSTED {"retryDelay": "27s"}', 27.0),
    ("Rate limit reached on requests per day (RPD).", MAX_COOLDOWN_S),
    ("Gemini returned 429: Too Many Requests", DEFAULT_COOLDOWN_S),
    ("Groq returned 429: try again in 9h", MAX_COOLDOWN_S),
    ("Gemini returned 503: overloaded", None),
])
def test_how_long_to_stay_away(message: str, seconds: float | None) -> None:
    assert cooldown_for(message) == pytest.approx(seconds) if seconds else cooldown_for(message) is None


def test_settings_build_the_chain_gemini_first() -> None:
    settings = Settings(
        llm_provider="gemini", llm_fallbacks=("groq",),
        transcription_provider="gemini", transcription_fallbacks=("groq",),
    )
    assert [d.name for d in build_llm_driver(settings).drivers] == ["gemini", "groq"]  # type: ignore[attr-defined]
    assert [d.name for d in build_transcription_driver(settings).drivers] == ["gemini", "groq"]  # type: ignore[attr-defined]
    single = Settings(llm_provider="groq", llm_fallbacks=("groq",))
    assert build_llm_driver(single).name == "groq"


async def test_one_groq_model_out_of_quota_does_not_bench_the_other() -> None:
    """Measured: gpt-oss-120b's 100 requests a day ran out; 20b's had not."""
    big = Scripted("groq", "Rate limit reached on requests per day (RPD). Please try again in 14m24s.")
    big._model = "openai/gpt-oss-120b"  # type: ignore[attr-defined]
    small = Scripted("groq")
    small._model = "openai/gpt-oss-20b"  # type: ignore[attr-defined]
    gemini = Scripted("gemini", *["GEMINI_API_KEY is not set"] * 2, retryable=False, ready=False)
    driver = FallbackLLMDriver([gemini, big, small])

    assert (await driver.complete_json(system="s", user="u")).provider == "groq"
    assert (await driver.complete_json(system="s", user="u")).provider == "groq"
    assert big.calls == 1 and small.calls == 2
    ready, detail = await driver.readiness()
    assert detail == "groq:ready (rate limited, cooling down) -> groq:ready"


def test_the_default_chain_ends_with_the_small_groq_model() -> None:
    chain = build_llm_driver(Settings(llm_provider="gemini", llm_fallbacks=("groq", "groq_small")))
    assert [getattr(d, "_model", None) for d in chain.drivers][1:] == [  # type: ignore[attr-defined]
        "openai/gpt-oss-120b", "openai/gpt-oss-20b"]
