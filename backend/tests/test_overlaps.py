"""After a talk: "that overlaps something you already have"."""

from __future__ import annotations

import datetime as dt

import pytest

from app.models.actions import Action, ActionType
from app.models.analysis import OWNER_SELF, DateResolution, SpeechAct
from app.models.tasks import Task
from app.services.overlaps import clash, of_action

DAY = dt.date(2027, 1, 14)


def task(title: str = "Team call", at: str | None = "16:00", **changes) -> Task:
    return Task(**{
        "user_id": "dev-user", "title": title, "owner": OWNER_SELF, "act": SpeechAct.COMMITMENT,
        "tz": "Asia/Kolkata", "due_date": DAY, "due_time": at and dt.time.fromisoformat(at),
        "due_resolution": DateResolution.CONFIDENT, **changes,
    })


def action(title: str = "Dentist", at: str = "16:30", **changes) -> Action:
    return Action(**{
        "user_id": "dev-user", "type": ActionType.CALENDAR_EVENT, "title": title, "reason": "r",
        "payload": {"date": DAY.isoformat(), "time": at, "tz": "Asia/Kolkata"},
        "source_session_id": "", "source_quote": "", **changes,
    })


def test_the_moment_is_the_one_on_the_clock_there() -> None:
    span = of_action(action(at="16:30"))
    assert span.start == int(dt.datetime(2027, 1, 14, 11, 0, tzinfo=dt.UTC).timestamp() * 1000)
    assert span.end - span.start == 3_600_000


def test_what_is_a_clash() -> None:
    new, old = action(), task()
    assert clash([new], [old]) == (new, old)


@pytest.mark.parametrize(
    ("new", "old"),
    [
        (action(at="17:00"), task()),  # one ends as the other starts
        (action(at="16:30"), task(duration_min=30)),
        (action(), task(at=None)),
        (action(), task(due_resolution=DateResolution.AMBIGUOUS)),
        (action(needs_clarification=True), task()),
        (action(title="team call."), task()),  # the same thing, said again
        (action(task_id="t1"), task(id="t1")),
        (action(type=ActionType.MESSAGE), task()),
        (action(payload={"date": DAY.isoformat()}), task()),
    ],
)
def test_what_is_not(new: Action, old: Task) -> None:
    assert clash([new], [old]) is None


async def collected(client, container, *, lock=False):
    first = (await client.get("/v1/notices")).json()
    actions = [action()]
    await container.briefing_service.notify_actions_ready("dev-user", 1, actions)
    if lock:
        async def on(_user_id: str) -> bool:
            return True

        container.lock_service.enabled = on
    [notice] = (await client.get("/v1/notices", params={"after": first["cursor"]})).json()["notices"]
    return notice


async def test_the_notice_says_so_and_gives_the_phone_the_times(client, container) -> None:
    await container.tasks_repo.put(task())
    notice = await collected(client, container)
    assert notice["body"].endswith("“Dentist” overlaps “Team call”.")
    assert notice["times"][0]["title"] == "Dentist"


async def test_somebody_elses_time_is_not_in_the_way(client, container) -> None:
    await container.tasks_repo.put(task(owner="Priya"))
    assert "overlaps" not in (await collected(client, container))["body"]


async def test_with_the_lock_on_nothing_is_said(client, container) -> None:
    await container.tasks_repo.put(task())
    notice = await collected(client, container, lock=True)
    assert notice["times"] == [] and "Dentist" not in str(notice)
