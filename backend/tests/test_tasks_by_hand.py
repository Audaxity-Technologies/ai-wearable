"""Tasks the user typed in, and how long things take."""

from __future__ import annotations

import datetime as dt
import uuid

from app.models.actions import Action, ActionType
from app.models.analysis import DateResolution, SpeechAct
from app.models.tasks import Task
from app.services.executors import LocalTaskExecutor

DENTIST = {
    "title": "  Dentist ",
    "tz": "Asia/Kolkata",
    "due_date": "2030-03-04",
    "due_time": "16:00",
    "duration_min": 30,
}


async def test_a_typed_task_is_theirs_and_certain(client) -> None:
    made = await client.post("/v1/tasks", json=DENTIST)
    assert made.status_code == 201, made.text
    task = made.json()
    assert task["title"] == "Dentist"
    assert task["side"] == "mine"
    assert task["due_resolution"] == "confident"
    assert task["duration_min"] == 30
    assert task["by_hand"] is True
    assert task["source_session_ids"] == []
    listed = (await client.get("/v1/tasks")).json()["tasks"]
    assert [t["id"] for t in listed] == [task["id"]]


async def test_a_day_is_optional_and_a_time_needs_one(client) -> None:
    bare = await client.post("/v1/tasks", json={"title": "Buy milk", "tz": "UTC"})
    assert bare.status_code == 201
    assert bare.json()["due_resolution"] == "none"
    assert bare.json()["duration_min"] is None

    for bad in (
        {"title": "Call", "tz": "UTC", "due_time": "10:00"},
        {"title": "   ", "tz": "UTC"},
        {"title": "Call", "tz": "Mars/Base"},
        {"title": "Call", "tz": "UTC", "duration_min": 0},
    ):
        response = await client.post("/v1/tasks", json=bad)
        assert response.status_code == 422, (bad, response.text)


async def test_pressing_add_twice_adds_one(client) -> None:
    body = {**DENTIST, "id": str(uuid.uuid4())}
    first = await client.post("/v1/tasks", json=body)
    again = await client.post("/v1/tasks", json=body)
    assert first.json()["id"] == again.json()["id"] == body["id"]
    assert (await client.get("/v1/tasks")).json()["total"] == 1

    # The same id from somebody else gives nothing away and changes nothing.
    other = await client.post("/v1/tasks", json=body, params={"user_id": "other"})
    assert other.status_code == 409
    assert "Dentist" not in other.text


async def test_the_length_can_be_changed(client) -> None:
    task = (await client.post("/v1/tasks", json=DENTIST)).json()
    moved = await client.patch(
        f"/v1/tasks/{task['id']}", json={"due_time": "17:30", "duration_min": 90}
    )
    assert moved.json()["due_time"] == "17:30:00"
    assert moved.json()["due_date"] == "2030-03-04"
    assert moved.json()["duration_min"] == 90


async def test_deleting_a_talk_keeps_what_was_typed(container) -> None:
    """A talk mentioned it later. The task was never that talk's to take."""
    service = container.task_service
    typed = await service.create_by_hand(user_id="u", title="Dentist", tz="UTC")
    heard = Task(user_id="u", title="Pay rent", owner="self", act=SpeechAct.COMMITMENT)
    for task in (typed, heard):
        task.source_session_ids = ["talk"]
        await container.tasks_repo.put(task)

    await service.delete_for_session("talk")

    left = await container.tasks_repo.list(user_id="u")
    assert [t.title for t in left] == ["Dentist"]
    assert left[0].source_session_ids == []


async def test_approving_a_new_time_on_the_same_day_moves_it(container) -> None:
    task = await container.task_service.create_by_hand(
        user_id="u", title="Dentist", tz="UTC",
        due_date=dt.date(2030, 3, 4), due_time=dt.time(16),
    )
    await LocalTaskExecutor(tasks=container.tasks_repo).execute(
        Action(
            user_id="u", type=ActionType.TASK, title="Dentist", reason="Moved",
            payload={"date": "2030-03-04", "time": "17:00"},
            source_session_id="", source_quote="", task_id=task.id,
        )
    )
    after = await container.tasks_repo.get(task.id)
    assert after.due_time == dt.time(17)
    assert after.due_resolution is DateResolution.CONFIDENT
