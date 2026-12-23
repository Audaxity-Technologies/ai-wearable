"""The AI usage meter: prices, token parsing and daily totals."""

from __future__ import annotations

import datetime as dt

import pytest

from app.repositories.json_repo import JsonRepository
from app.services import usage


def test_intro_price_applies_until_the_end_of_december():
    december = usage.estimate_usd(
        "gemini", "gemini-3.8-flash", input_tokens=1_000_000, day=dt.date(2026, 12, 22)
    )
    january = usage.estimate_usd(
        "gemini", "gemini-3.8-flash", input_tokens=1_000_000, day=dt.date(2027, 1, 1)
    )
    assert december == pytest.approx(0.75)
    assert january == pytest.approx(1.50)


def test_longest_prefix_wins_and_unknown_models_err_high():
    assert usage.price_for("groq", "whisper-large-v3-turbo").audio_per_hour == 0.04
    assert usage.price_for("groq", "whisper-large-v3").audio_per_hour == 0.111
    assert usage.price_for("other", "x") is usage.DEFAULT_PRICE


def test_token_parsing():
    assert usage.gemini_tokens(
        {"usageMetadata": {"promptTokenCount": 10, "candidatesTokenCount": 3, "thoughtsTokenCount": 2}}
    ) == (10, 5)
    assert usage.openai_tokens({"usage": {"prompt_tokens": 7, "completion_tokens": 4}}) == (7, 4)
    assert usage.interaction_tokens({}) == (0, 0)


async def test_meter_adds_up_and_survives_a_restart(tmp_path):
    repo = JsonRepository(tmp_path / "usage_days.json", usage.UsageDay)
    meter = usage.UsageMeter()
    meter.attach(repo)
    await meter.record(provider="groq", model="openai/gpt-oss-120b", kind="llm",
                       input_tokens=1_000_000, output_tokens=0)
    await meter.record(provider="groq", model="openai/gpt-oss-120b", kind="llm",
                       input_tokens=1_000_000, output_tokens=0, ok=False)

    again = usage.UsageMeter()
    again.attach(repo)
    await again.record(provider="groq", model="whisper-large-v3", kind="transcription",
                       audio_seconds=3600)
    [day] = await again.days(1)
    line = day.lines["groq:openai/gpt-oss-120b:llm"]
    assert line.calls == 2 and line.failed == 1
    assert day.cost_usd == pytest.approx(0.30 + 0.111)
