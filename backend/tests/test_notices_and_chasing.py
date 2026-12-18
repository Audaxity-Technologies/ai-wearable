"""Notices the phone collects, and nudges for promises that are late."""

from __future__ import annotations

import datetime as dt

from app.models.analysis import DateResolution, SpeechAct
from app.models.domain import Session
from app.models.tasks import Task
from app.models.users import User
from app.services.notices import Notice

NOW = dt.datetime(2026, 12, 17, 6, tzinfo=dt.UTC)
USER = User(id="u1", email="a@b.c", password_hash="x", display_name="Manan", tz="Asia/Kolkata")


async def seed(container, **changes):
    await container.sessions_repo.put(
        Session(id="s1", user_id="u1", tz="Asia/Kolkata", started_at=NOW)
    )
    fields = {
        "user_id": "u1",
        "title": "Send the invoice",
        "owner": "Priya",
        "act": SpeechAct.COMMITMENT,
        "due_date": dt.date(2026, 12, 12),
        "due_resolution": DateResolution.CONFIDENT,
        "source_session_ids": ["s1"],
        "source_quotes": ["I will send the invoice by Saturday."],
        **changes,
    }
    await container.tasks_repo.put(Task(**fields))


async def test_a_late_promise_is_chased_once(container):
    await seed(container)
    [nudge] = await container.chasing_service.propose(USER, now=NOW)
    assert nudge.title == "Nudge Priya"
    assert "send the invoice" in nudge.payload["message"]
    assert "5 days ago" in nudge.reason
    assert await container.chasing_service.propose(USER, now=NOW) == []


async def test_only_other_peoples_late_dated_promises_are_chased(container):
    await seed(container, owner="Manan")
    await seed(container, owner="unknown")
    await seed(container, due_date=dt.date(2026, 12, 20))
    await seed(container, due_resolution=DateResolution.AMBIGUOUS)
    await seed(container, due_date=dt.date(2026, 9, 1))
    assert await container.chasing_service.propose(USER, now=NOW) == []


async def test_what_cannot_be_pushed_waits_for_the_phone(client, container):
    await seed(container)
    me = {"user_id": "u1"}
    first = (await client.get("/v1/notices", params=me)).json()
    assert first["notices"] == []  # no backlog for a phone's first call

    nudges = await container.chasing_service.propose(USER, now=NOW)
    await container.briefing_service.notify_actions_ready("u1", 1, nudges)
    after = {"after": first["cursor"]}
    got = (await client.get("/v1/notices", params=me | after)).json()
    assert [n["title"] for n in got["notices"]] == ["A message to Priya is ready"]
    assert got["notices"][0]["route"] == "/approvals"

    again = await client.get("/v1/notices", params=me | {"after": got["cursor"]})
    assert again.json()["notices"] == []
    other = await client.get("/v1/notices", params={"user_id": "u2"} | after)
    assert other.json()["notices"] == []

    await container.sessions_repo.delete("s1")
    gone = await client.get("/v1/notices", params=me | after)
    assert gone.json()["notices"] == []


async def test_old_notices_are_removed(container):
    old = Notice(user_id="u1", kind="k", title="t", body="b")
    old.created_at = dt.datetime.now(dt.UTC) - dt.timedelta(days=3)
    await container.notice_service.add(old)
    await container.notice_service.since("u1", old.created_at - dt.timedelta(days=1))
    assert await container.notice_service._notices.get(old.id) is None  # noqa: SLF001


async def test_a_wake_up_call_reaches_the_phone_but_never_late(container):
    start = dt.datetime.now(dt.UTC) - dt.timedelta(hours=1)
    await container.briefing_service.send_wake_request(USER, reason="Standup")
    [call] = (await container.notice_service.since("u1", start)).notices
    assert (call.title, call.body) == ("Start recording?", "Standup")
    call.created_at -= dt.timedelta(minutes=30)
    await container.notice_service.add(call)
    assert (await container.notice_service.since("u1", start)).notices == []
