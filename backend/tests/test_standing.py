"""The profile page's numbers, and what the server's log may hold."""

from __future__ import annotations

import datetime as dt
import json
import logging

import pytest
from httpx import AsyncClient
from pydantic import BaseModel, ValidationError

from app.container import Container
from app.core.logging import JsonFormatter
from app.models.actions import Action, ActionStatus, ActionType
from app.models.chat import ChatThread, ChatTurn, TurnRole
from app.models.analysis import SpeechAct
from app.models.domain import Session
from app.models.people import Person
from app.models.tasks import Task, TaskStatus
from app.models.users import User
from app.services.standing import WEEKS, StandingService
from tests.test_auth import auth_client, auth_container, auth_settings, register_and_login  # noqa: F401

#: A Thursday. Half past midnight in India is still Wednesday in UTC.
NOW = dt.datetime(2026, 12, 24, 6, 0, tzinfo=dt.UTC)
JUST_AFTER_MIDNIGHT = dt.datetime(2026, 12, 23, 19, 0, tzinfo=dt.UTC)
IST = "Asia/Kolkata"


def _service(c: Container) -> StandingService:
    return StandingService(
        sessions=c.sessions_repo, tasks=c.tasks_repo, actions=c.actions_repo,
        threads=c.chat_threads_repo, people=c.people_repo, activity=c.activity,
    )


def _user(uid: str = "u1") -> User:
    return User(
        id=uid, email=f"{uid}@example.com", password_hash="x", display_name="Asha",
        created_at=NOW - dt.timedelta(days=10),
    )


def _talk(uid: str, when: dt.datetime, minutes: int = 30, words: int = 50) -> Session:
    return Session(
        user_id=uid, tz=IST, started_at=when, duration_s=minutes * 60,
        title="Secret plan", transcript=" ".join(["hush"] * words),
    )


async def test_everything_is_counted_on_the_day_it_was_for_them(container: Container):
    c = container
    await c.sessions_repo.put(_talk("u1", JUST_AFTER_MIDNIGHT))
    await c.sessions_repo.put(_talk("u1", NOW - dt.timedelta(days=3)))
    await c.sessions_repo.put(_talk("u2", NOW))  # somebody else's
    for status, when in ((TaskStatus.DONE, NOW), (TaskStatus.PENDING, None)):
        await c.tasks_repo.put(Task(
            user_id="u1", title="Secret plan", owner="self", act=SpeechAct.COMMITMENT,
            status=status, completed_at=when,
        ))
    for status in (ActionStatus.EXECUTED, ActionStatus.FAILED, ActionStatus.REJECTED,
                   ActionStatus.PROPOSED):
        await c.actions_repo.put(Action(
            user_id="u1", type=next(iter(ActionType)), title="t", status=status, reason="r",
            source_session_id="s", source_quote="q",
            decided_at=None if status is ActionStatus.PROPOSED else NOW,
        ))
    await c.chat_threads_repo.put(ChatThread(user_id="u1", turns=[
        ChatTurn(role=TurnRole.USER, text="hush", created_at=NOW),
        ChatTurn(role=TurnRole.ASSISTANT, text="hush", created_at=NOW),
    ]))
    await c.people_repo.put(Person(user_id="u1", canonical_name="Asha", is_self=True))
    await c.people_repo.put(Person(user_id="u1", canonical_name="Pulkit"))

    found = await _service(c).of(_user(), tz=IST, now=NOW)

    assert (found.talks, found.talk_s, found.words, found.people) == (2, 3600, 100, 1)
    # A failed action was still approved; a rejected one was not.
    assert (found.done, found.approved, found.asked) == (1, 2, 1)
    assert [d.date.isoformat() for d in found.days] == ["2026-12-21", "2026-12-24"]
    assert found.days[1].total == 1 + 1 + 2 + 1
    assert found.since == dt.date(2026, 12, 14)
    assert found.talks_mostly is None  # two talks are not a habit

    # Counts only: nothing said, and nobody's name but their own.
    whole = found.model_dump_json()
    assert not any(word in whole for word in ("Secret", "hush", "Pulkit"))


async def test_the_grid_is_whole_weeks_and_older_days_still_count_in_totals(
    container: Container,
):
    await container.sessions_repo.put(_talk("u1", NOW - dt.timedelta(days=500)))
    found = await _service(container).of(_user(), tz=IST, now=NOW)
    assert found.grid_from.weekday() == 0
    assert (found.today - found.grid_from).days // 7 == WEEKS - 1
    assert found.talks == 1 and found.days == []
    assert found.since == (NOW - dt.timedelta(days=500)).date()


async def test_milestones_and_time_of_day(container: Container):
    for n in range(10):
        await container.sessions_repo.put(
            _talk("u1", NOW - dt.timedelta(days=n), minutes=66)
        )
    found = await _service(container).of(_user(), tz=IST, now=NOW)
    by_key = {m.key: m for m in found.milestones}
    assert by_key["ten_talks"].reached and by_key["ten_hours"].reached
    assert (by_key["fifty_talks"].have, by_key["fifty_talks"].reached) == (10, False)
    assert not by_key["first_done"].reached
    assert found.talks_mostly == "morning"  # 11:30 in India
    # A number that falls when somebody rests is one we said we would not show.
    assert not any("streak" in field for field in type(found).model_fields)


async def test_a_new_account_gets_an_empty_page_not_an_error(container: Container):
    found = await _service(container).of(_user("new"), tz=IST, now=NOW)
    assert (found.talks, found.active_days, found.days) == (0, 0, [])
    assert not any(m.reached for m in found.milestones)


async def test_over_the_api_and_the_colour_is_kept(auth_client: AsyncClient):  # noqa: F811
    headers = {"Authorization": f"Bearer {await register_and_login(auth_client)}"}
    page = (await auth_client.get("/v1/profile/standing", headers=headers)).json()
    assert page["card_color"] == "lilac"
    changed = await auth_client.patch(
        "/v1/auth/me", headers=headers, json={"card_color": "mint", "display_name": "Asha R"}
    )
    assert changed.status_code == 200
    page = (await auth_client.get("/v1/profile/standing", headers=headers)).json()
    assert (page["card_color"], page["display_name"]) == ("mint", "Asha R")
    refused = await auth_client.patch(
        "/v1/auth/me", headers=headers, json={"card_color": "url(x)"}
    )
    assert refused.status_code == 422


def _line(**context) -> str:  # noqa: ANN003
    record = logging.LogRecord("x", logging.INFO, "", 0, "event", None, None)
    record.context = context
    return JsonFormatter().format(record)


def test_the_log_never_holds_what_somebody_said():
    class Reply(BaseModel):
        due: int

    with pytest.raises(ValidationError) as refused:
        Reply.model_validate({"due": "call the clinic, it is private"})
    whole = str(refused.value)
    # Callers cut the text short, so it can end in the middle of the quote.
    for text in (whole, whole[: whole.index("clinic") + 8]):
        assert "clinic" in text and "clinic" not in _line(reason=text)
    assert "clinic" not in _line(terms=["clinic"], question="which clinic")
    assert json.loads(_line(terms=3))["terms"] == 3

