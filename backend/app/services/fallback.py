"""Providers in order: the first that answers wins.

Gemini first, Groq when Gemini cannot answer - for the LLM and for speech to
text alike. Ported from the Minutes backend's `LLMClient`, which learnt three
things the hard way, all kept here:

- **A provider with no key is skipped, not failed.** Until GEMINI_API_KEY is
  set the chain is simply Groq, exactly as before.
- **A rate limit says how long to stay away.** Groq and Gemini both state it
  ("try again in 5m24s"). The provider is skipped for that long instead of
  being asked again on every call; a daily limit with no stated wait is
  skipped for an hour. Nightly consolidation makes a call per conversation,
  and without this each one would first spend a request on a provider that
  has already said no.
- **"Every provider is down" is its own answer**, retryable if any failure
  was, so the caller's retry policy (pipeline jobs, consolidation) decides
  what happens next rather than the chain guessing.

No retries inside the chain: each provider is tried once per call. Callers
already retry, and two layers of retries multiply into minutes of waiting.
"""

from __future__ import annotations

import re
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from typing import Generic, TypeVar

from app.core.errors import LLMError, SpeechError, TranscriptionError
from app.core.logging import get_logger, log_event
from app.services.llm.base import EXTRACTION_SEED, LLMDriver, LLMResponse
from app.services.speech.base import SpeechDriver, SpeechResult
from app.services.transcription.base import TranscriptionDriver, TranscriptionResult

logger = get_logger(__name__)

_RETRY_AFTER = re.compile(
    r"(?:try again in|retry in|retryDelay\"?:\s*\"?)\s*((?:[0-9]*\.?[0-9]+\s*(?:ms|h|m|s)\s*)+)",
    re.IGNORECASE,
)
_PART = re.compile(r"([0-9]*\.?[0-9]+)\s*(ms|h|m|s)", re.IGNORECASE)
_SECONDS = {"ms": 0.001, "s": 1.0, "m": 60.0, "h": 3600.0}
_DAILY = re.compile(r"per day|\b(TPD|RPD)\b|daily|quota", re.IGNORECASE)
_RATE_LIMITED = re.compile(r"\b429\b|rate limit|too many requests|RESOURCE_EXHAUSTED", re.IGNORECASE)
#: Not a failure of the provider, just not something it can do here: no key,
#: terms not yet accepted in its console, or a language it does not speak.
#: Skipped without a cooldown or a retry.
_NOT_CONFIGURED = re.compile(
    r"API_KEY is not set|model_terms_required|does not speak", re.IGNORECASE
)

#: Skip a rate-limited provider for at most this long, whatever it says.
MAX_COOLDOWN_S = 3600.0
#: When it is rate limited and says nothing: a minute, or an hour if daily.
DEFAULT_COOLDOWN_S = 60.0


def cooldown_for(message: str) -> float | None:
    """Seconds to stay away from a provider after this failure, or None."""
    if not _RATE_LIMITED.search(message):
        return None
    if match := _RETRY_AFTER.search(message):
        stated = sum(
            float(value) * _SECONDS[unit.lower()]
            for value, unit in _PART.findall(match.group(1))
        )
        return min(MAX_COOLDOWN_S, max(1.0, stated))
    return MAX_COOLDOWN_S if _DAILY.search(message) else DEFAULT_COOLDOWN_S


D = TypeVar("D")
R = TypeVar("R")


@dataclass
class _Chain(Generic[D]):
    drivers: Sequence[D]
    kind: str
    error: type[Exception]
    clock: Callable[[], float] = time.monotonic
    #: Cooldowns by position in the chain, not by provider: Groq limits
    #: each model separately, so gpt-oss-120b being out says nothing about
    #: gpt-oss-20b.
    _until: dict[int, float] = field(default_factory=dict)

    @staticmethod
    def _label(driver: object) -> str:
        model = getattr(driver, "_model", None)
        name = getattr(driver, "name", "?")
        return f"{name}:{model}" if model else name

    async def run(self, call: Callable[[D], Awaitable[R]]) -> R:
        failures: list[str] = []
        retryable = False
        now = self.clock()
        for index, driver in enumerate(self.drivers):
            name = self._label(driver)
            if self._until.get(index, 0.0) > now:
                failures.append(f"{name}: cooling down after a rate limit")
                retryable = True
                continue
            try:
                return await call(driver)
            except self.error as exc:
                message = str(exc)
                if _NOT_CONFIGURED.search(message):
                    failures.append(f"{name}: not configured")
                    continue
                retryable = retryable or bool(getattr(exc, "retryable", True))
                failures.append(f"{name}: {message[:200]}")
                if (wait := cooldown_for(message)) is not None:
                    self._until[index] = now + wait
                log_event(
                    logger, f"{self.kind}.provider_failed", provider=name,
                    cooldown_s=wait, falling_back=driver is not self.drivers[-1],
                )
        raise self.error(  # type: ignore[call-arg]
            "Every provider failed - " + "; ".join(failures),
            retryable=retryable,
        )

    async def readiness(self) -> tuple[bool, str]:
        details: list[str] = []
        ready_any = False
        for index, driver in enumerate(self.drivers):
            ready, detail = await driver.readiness()  # type: ignore[attr-defined]
            if ready:
                ready_any = True
                if self._until.get(index, 0.0) > self.clock():
                    detail += " (rate limited, cooling down)"
                details.append(detail)
        if not ready_any:
            return False, "no provider configured"
        return True, " -> ".join(details)


class FallbackLLMDriver:
    """`LLMDriver` over several, in order. Reports the one that answered in
    `LLMResponse.provider`, so a fallback is visible in every log and result."""

    name = "fallback"

    def __init__(self, drivers: Sequence[LLMDriver], *, clock: Callable[[], float] = time.monotonic) -> None:
        if not drivers:
            raise ValueError("at least one driver")
        self._chain = _Chain(drivers, "llm", LLMError, clock)

    @property
    def drivers(self) -> Sequence[LLMDriver]:
        return self._chain.drivers

    async def complete_json(
        self, *, system: str, user: str, temperature: float = 0.0,
        seed: int | None = EXTRACTION_SEED,
    ) -> LLMResponse:
        return await self._chain.run(
            lambda d: d.complete_json(system=system, user=user, temperature=temperature, seed=seed)
        )

    async def readiness(self) -> tuple[bool, str]:
        return await self._chain.readiness()


class FallbackTranscriptionDriver:
    """`TranscriptionDriver` over several, in order."""

    name = "fallback"

    def __init__(
        self, drivers: Sequence[TranscriptionDriver], *, clock: Callable[[], float] = time.monotonic
    ) -> None:
        if not drivers:
            raise ValueError("at least one driver")
        self._chain = _Chain(drivers, "transcription", TranscriptionError, clock)

    @property
    def drivers(self) -> Sequence[TranscriptionDriver]:
        return self._chain.drivers

    async def transcribe(
        self,
        audio: bytes,
        *,
        filename: str,
        language: str | None = None,
        vocabulary: tuple[str, ...] = (),
    ) -> TranscriptionResult:
        return await self._chain.run(
            lambda d: d.transcribe(
                audio, filename=filename, language=language, vocabulary=vocabulary
            )
        )

    async def readiness(self) -> tuple[bool, str]:
        return await self._chain.readiness()


class FallbackSpeechDriver:
    """`SpeechDriver` over several, in order."""

    name = "fallback"

    def __init__(
        self, drivers: Sequence[SpeechDriver], *, clock: Callable[[], float] = time.monotonic
    ) -> None:
        if not drivers:
            raise ValueError("at least one driver")
        self._chain = _Chain(drivers, "speech", SpeechError, clock)

    @property
    def drivers(self) -> Sequence[SpeechDriver]:
        return self._chain.drivers

    async def synthesize(self, text: str) -> SpeechResult:
        return await self._chain.run(lambda d: d.synthesize(text))

    async def readiness(self) -> tuple[bool, str]:
        return await self._chain.readiness()
