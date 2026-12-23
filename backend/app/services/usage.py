"""What the AI providers were asked to do, and roughly what it cost.

Every model call reports here: tokens in and out, seconds of audio, and an
estimated price. Totals are kept per day (UTC) in the `usage_days`
collection, unencrypted on purpose: they hold counts and model names, never
anything anyone said, and being readable straight from the database is the
point (`SELECT convert_from(data, 'utf8')::json FROM records WHERE
collection = 'usage_days'`).

Prices are estimates from the providers' public price pages, kept in
`PRICES` below. When a provider changes its prices, change the table; old
days keep the cost they were logged with.
"""

from __future__ import annotations

import asyncio
import datetime as dt
from dataclasses import dataclass

from pydantic import BaseModel, Field

from app.core.logging import get_logger, log_event

logger = get_logger(__name__)


@dataclass(frozen=True)
class Price:
    """US dollars per million tokens, and per hour of audio where billed so."""

    input_per_m: float = 0.0
    output_per_m: float = 0.0
    audio_per_hour: float = 0.0
    #: Until this day (inclusive) the `intro` price applies instead.
    intro_until: dt.date | None = None
    intro: "Price | None" = None

    def on(self, day: dt.date) -> "Price":
        if self.intro and self.intro_until and day <= self.intro_until:
            return self.intro
        return self


#: Matched by prefix against "provider:model", longest prefix first.
#: Sources: ai.google.dev/gemini-api/docs/pricing and groq.com/pricing,
#: checked 2026-12-22. Unknown models fall back to `DEFAULT_PRICE`, which
#: errs high so a missing entry overstates rather than hides a cost.
PRICES: dict[str, Price] = {
    "gemini:gemini-3.8-flash": Price(
        input_per_m=1.50,
        output_per_m=7.50,
        intro_until=dt.date(2026, 12, 31),
        intro=Price(input_per_m=0.75, output_per_m=3.75),
    ),
    "gemini:gemini-3.6-flash": Price(input_per_m=1.50, output_per_m=7.50),
    "gemini:gemini-3.5-flash-lite": Price(input_per_m=0.30, output_per_m=1.50),
    # Speech-to-text model: audio-token price not published separately;
    # priced as a Flash model with audio input.
    "gemini:gemini-transcribe": Price(input_per_m=1.00, output_per_m=3.75),
    "gemini:": Price(input_per_m=1.00, output_per_m=4.00),
    "groq:openai/gpt-oss-120b": Price(input_per_m=0.15, output_per_m=0.75),
    "groq:openai/gpt-oss-20b": Price(input_per_m=0.10, output_per_m=0.50),
    "groq:whisper-large-v3-turbo": Price(audio_per_hour=0.04),
    "groq:whisper-large-v3": Price(audio_per_hour=0.111),
    "groq:": Price(input_per_m=0.60, output_per_m=0.80),
}
DEFAULT_PRICE = Price(input_per_m=2.0, output_per_m=10.0, audio_per_hour=0.5)


def price_for(provider: str, model: str) -> Price:
    key = f"{provider}:{model}"
    best = ""
    for prefix in PRICES:
        if key.startswith(prefix) and len(prefix) > len(best):
            best = prefix
    return PRICES[best] if best else DEFAULT_PRICE


def estimate_usd(
    provider: str,
    model: str,
    *,
    input_tokens: int = 0,
    output_tokens: int = 0,
    audio_seconds: float = 0.0,
    day: dt.date | None = None,
) -> float:
    price = price_for(provider, model).on(day or dt.datetime.now(dt.UTC).date())
    return (
        input_tokens * price.input_per_m / 1_000_000
        + output_tokens * price.output_per_m / 1_000_000
        + audio_seconds / 3600 * price.audio_per_hour
    )


class UsageLine(BaseModel):
    calls: int = 0
    failed: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    audio_seconds: float = 0.0
    cost_usd: float = 0.0


class UsageDay(BaseModel):
    """One UTC day of AI use. `id` is the date, e.g. "2026-12-22"."""

    id: str
    lines: dict[str, UsageLine] = Field(default_factory=dict)
    cost_usd: float = 0.0
    updated_at: dt.datetime = Field(default_factory=lambda: dt.datetime.now(dt.UTC))


class UsageMeter:
    """Adds each call to today's totals and saves them.

    Never raises: a failure to count must not fail the call being counted.
    """

    def __init__(self) -> None:
        self._repo = None
        self._day: UsageDay | None = None
        self._lock = asyncio.Lock()

    def attach(self, repo) -> None:  # Repository[UsageDay]
        self._repo = repo
        self._day = None

    async def record(
        self,
        *,
        provider: str,
        model: str,
        kind: str,
        input_tokens: int = 0,
        output_tokens: int = 0,
        audio_seconds: float = 0.0,
        ok: bool = True,
    ) -> float:
        try:
            today = dt.datetime.now(dt.UTC).date()
            cost = estimate_usd(
                provider,
                model,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                audio_seconds=audio_seconds,
                day=today,
            )
            log_event(
                logger,
                "ai.usage",
                provider=provider,
                model=model,
                kind=kind,
                ok=ok,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                audio_seconds=round(audio_seconds, 1),
                cost_usd=round(cost, 6),
            )
            async with self._lock:
                day = await self._today(today)
                line = day.lines.setdefault(f"{provider}:{model}:{kind}", UsageLine())
                line.calls += 1
                line.failed += 0 if ok else 1
                line.input_tokens += input_tokens
                line.output_tokens += output_tokens
                line.audio_seconds += audio_seconds
                line.cost_usd += cost
                day.cost_usd += cost
                day.updated_at = dt.datetime.now(dt.UTC)
                if self._repo is not None:
                    await self._repo.put(day)
            return cost
        except Exception as exc:  # noqa: BLE001 - counting is best effort
            log_event(logger, "ai.usage_failed", error=str(exc)[:200])
            return 0.0

    async def _today(self, today: dt.date) -> UsageDay:
        key = today.isoformat()
        if self._day is None or self._day.id != key:
            stored = await self._repo.get(key) if self._repo is not None else None
            self._day = stored or UsageDay(id=key)
        return self._day

    async def days(self, count: int = 7) -> list[UsageDay]:
        today = dt.datetime.now(dt.UTC).date()
        out: list[UsageDay] = []
        for back in range(count):
            key = (today - dt.timedelta(days=back)).isoformat()
            found = await self._repo.get(key) if self._repo is not None else None
            if found:
                out.append(found)
        return out


#: One meter per process. The container attaches its repository at start.
meter = UsageMeter()


def gemini_tokens(body: dict) -> tuple[int, int]:
    """(input, output) from a Gemini response. Thinking is billed as output."""
    meta = body.get("usageMetadata") or {}
    prompt = int(meta.get("promptTokenCount") or 0)
    output = int(meta.get("candidatesTokenCount") or 0) + int(
        meta.get("thoughtsTokenCount") or 0
    )
    return prompt, output


def interaction_tokens(body: dict) -> tuple[int, int]:
    """(input, output) from a Gemini Interactions response, if it says."""
    if body.get("usageMetadata"):
        return gemini_tokens(body)
    use = body.get("usage") or {}
    tokens_in = use.get("total_input_tokens") or use.get("input_tokens") or 0
    tokens_out = use.get("total_output_tokens") or use.get("output_tokens") or 0
    return int(tokens_in or 0), int(tokens_out or 0)


def openai_tokens(body: dict) -> tuple[int, int]:
    """(input, output) from an OpenAI-shaped response (Groq)."""
    usage = body.get("usage") or {}
    return int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0)
