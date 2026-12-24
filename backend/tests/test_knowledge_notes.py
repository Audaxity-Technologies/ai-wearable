"""Notes for recordings that hold knowledge, and long recordings that
survive a busy model."""

from __future__ import annotations

import json

import pytest

from app.core.errors import LLMError
from app.services import analysis as analysis_module
from app.services.analysis import AnalysisService
from app.services.llm.fake_driver import DEFAULT_ANALYSIS, FakeLLMDriver
from app.services.llm.base import LLMResponse
from tests.test_analysis import make_session

LECTURE = (
    "Today we look at photosynthesis. Plants turn light, water and carbon "
    "dioxide into glucose and oxygen. The light reactions happen in the "
    "thylakoid membranes. The Calvin cycle happens in the stroma."
)


def payload(**overrides) -> str:
    data = json.loads(json.dumps(DEFAULT_ANALYSIS))
    data["items"] = []
    data.update(overrides)
    return json.dumps(data)


async def test_learning_recording_keeps_notes_and_kind() -> None:
    notes = [
        {
            "heading": "Photosynthesis",
            "points": ["Light, water and CO2 become glucose and oxygen."],
            "quote": "Plants turn light, water and carbon dioxide into glucose and oxygen.",
        },
        {
            "heading": "Where it happens",
            "points": ["Light reactions: thylakoids.", "Calvin cycle: stroma."],
            "quote": "This sentence was never said.",
        },
        {"heading": "Empty", "points": [], "quote": ""},
    ]
    driver = FakeLLMDriver(responses=[payload(kind="Learning", notes=notes)])
    result = await AnalysisService(driver=driver).analyze(make_session(LECTURE))

    assert result.kind == "learning"
    assert [n.heading for n in result.notes] == ["Photosynthesis", "Where it happens"]
    assert result.notes[0].quote.startswith("Plants turn light")
    # A quote that is not in the transcript is never shown as the user's words.
    assert result.notes[1].quote == ""


async def test_unknown_kind_falls_back_to_conversation() -> None:
    driver = FakeLLMDriver(responses=[payload(kind="podcast-ish")])
    result = await AnalysisService(driver=driver).analyze(make_session(LECTURE))
    assert result.kind == "conversation"
    assert result.notes == []


class FlakyDriver(FakeLLMDriver):
    """Fails the second call only."""

    async def complete_json(self, **kwargs) -> LLMResponse:  # type: ignore[override]
        self.calls.append((kwargs["system"], kwargs["user"]))
        if len(self.calls) in (2, 3):
            raise LLMError("busy", retryable=True)
        return LLMResponse(
            text=payload(kind="learning", notes=[]), provider="fake", model="m"
        )


async def test_one_busy_window_costs_that_window_only(monkeypatch) -> None:
    monkeypatch.setattr(analysis_module, "WINDOW_RETRY_S", 0)
    long = "\n".join(f"Line {i} about the lecture topic number {i}." for i in range(3000))
    driver = FlakyDriver()
    result = await AnalysisService(driver=driver).analyze(make_session(long))
    assert not result.degraded
    assert result.degraded_reason and "could not be analysed" in result.degraded_reason
    assert result.kind == "learning"


async def test_every_window_failing_raises_for_a_later_retry(monkeypatch) -> None:
    monkeypatch.setattr(analysis_module, "WINDOW_RETRY_S", 0)
    long = "\n".join(f"Line {i} about the lecture topic number {i}." for i in range(3000))
    driver = FakeLLMDriver(fail=True)
    with pytest.raises(LLMError):
        await AnalysisService(driver=driver).analyze(make_session(long))
