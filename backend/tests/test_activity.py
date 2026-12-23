"""Days of use and the "very disappointed" question."""

from __future__ import annotations

from httpx import AsyncClient

from app.container import Container
from app.services.activity import ActivityDay


async def test_days_are_counted_once_and_not_for_background_checks(container: Container):
    log = container.activity
    await log.touch("u1", "/v1/sessions")
    await log.touch("u1", "/v1/ask")
    await log.touch("u2", "/v1/notices/pending")
    assert await log.active_days("u1") == 1
    assert await log.active_days("u2") == 0


async def test_survey_is_due_after_five_days_and_asked_once(
    client: AsyncClient, container: Container
):
    state = (await client.get("/v1/account/survey")).json()
    assert state["due"] is False

    for day in range(5):
        date = f"2026-12-0{day + 1}"
        await container.activity._days.put(  # noqa: SLF001 - five past days
            ActivityDay(id=f"{date}:dev-user", user_id="dev-user", day=date)
        )
    assert (await client.get("/v1/account/survey")).json()["due"] is True

    answered = await client.post("/v1/account/survey", json={"answer": "very"})
    assert answered.json() == {"due": False, "answer": "very", "active_days": 5}
    assert (await client.get("/v1/account/survey")).json()["due"] is False

