"""A model that goes quiet must not hold up twelve words for three minutes."""

import httpx
import pytest

from app.core.errors import LLMError
from app.services.llm.gemini_driver import GeminiLLMDriver


async def _wait_for(user: str) -> tuple[float, str]:
    seen: list[float] = []

    async def silent(request: httpx.Request) -> httpx.Response:
        seen.append(request.extensions["timeout"]["read"])
        raise httpx.ReadTimeout("quiet", request=request)

    driver = GeminiLLMDriver(api_key="k", timeout_s=180, transport=httpx.MockTransport(silent))
    with pytest.raises(LLMError) as caught:
        await driver.complete_json(system="s", user=user)
    assert caught.value.retryable
    return seen[0], str(caught.value)


async def test_a_short_talk_waits_under_a_minute_and_an_hour_long_one_gets_its_time() -> None:
    short, said = await _wait_for("I like tea. " * 10)
    assert 40 <= short < 60 and f"{short:.0f}s" in said
    hour, _ = await _wait_for("x" * 50_000)
    assert 150 <= hour <= 180
    day, _ = await _wait_for("x" * 500_000)
    assert day == 180
