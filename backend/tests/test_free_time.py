""" "Am I free?": what counts as asking it, and which hour is meant.

And aloud: the phone is asked, because the calendar is there and stays there.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
from contextlib import asynccontextmanager

import pytest

from app.models.actions import ActionStatus
from app.models.users import User
from app.services import live
from app.services.free_time import read

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
#: A Tuesday morning.
NOW = dt.datetime(2026, 12, 29, 10, 0, tzinfo=IST)


def asked(question: str):
    found = read(question, tz="Asia/Kolkata", now=NOW)
    return found and (found.date.strftime("%d %b"), found.days, found.time, found.minutes)


@pytest.mark.parametrize(
    ("question", "about"),
    [
        ("Am I free Thursday at 4?", ("31 Dec", 1, "16:00", None)),
        ("am i free tomorrow", ("30 Dec", 1, None, None)),
        ("Am I free?", ("29 Dec", 1, None, None)),
        ("Am I free at 7pm?", ("29 Dec", 1, "19:00", None)),
        ("Will I be free on Friday at 10?", ("01 Jan", 1, "10:00", None)),
        ("When am I free this week?", ("29 Dec", 6, None, None)),
        ("When am I free?", ("29 Dec", 7, None, None)),
        ("Are we free next week?", ("04 Jan", 7, None, None)),
        ("Am I free this weekend?", ("02 Jan", 2, None, None)),
        ("Am I busy tomorrow evening?", ("30 Dec", 1, "17:00", 240)),
        ("Am I free tomorrow from 2 to 4?", ("30 Dec", 1, "14:00", 120)),
        ("Am I free on Friday between 11 and 1?", ("01 Jan", 1, "11:00", 120)),
        ("Am I free on 5 January at 10:30 am for two hours?", ("05 Jan", 1, "10:30", 120)),
        ("Do I have anything on Thursday?", ("31 Dec", 1, None, None)),
        ("What's on my calendar tomorrow?", ("30 Dec", 1, None, None)),
        ("kya main kal 4 baje free hoon?", ("30 Dec", 1, "16:00", None)),
        ("main thursday ko 11 se 1 baje khali hoon?", ("31 Dec", 1, "11:00", 120)),
        ("क्या मैं कल शाम 5 बजे फ्री हूँ?", ("30 Dec", 1, "17:00", None)),
        ("kal mere paas time hai kya", ("30 Dec", 1, None, None)),
    ],
)
def test_which_time_is_meant(question: str, about: tuple) -> None:
    assert asked(question) == about


@pytest.mark.parametrize(
    "question",
    [
        # A day in words nobody here knows. Today's answer would be wrong.
        "Am I free on my birthday?",
        "Do I have anything on the budget?",
        "Do I have to call Priya tomorrow?",
        "Do I have any tasks tomorrow?",
        "What did I say about being free on Thursday?",
        "Is Priya free on Thursday?",
        "Rahul kal free hai kya?",
        "Am I free to share the deck?",
        "kal main free tha kya",
        "What did I promise this week?",
        "When is the launch?",
        "",
    ],
)
def test_what_is_not_that_question(question: str) -> None:
    assert asked(question) is None


def test_it_is_answered_in_the_language_it_was_asked_in() -> None:
    said = [read(q, now=NOW).language for q in ("Am I free?", "kal main free hoon?", "क्या मैं कल फ्री हूँ?")]
    assert said == ["english", "hinglish", "hindi"]


# --- typed: no search, no model --------------------------------------------------


async def test_ask_hands_the_question_to_a_phone_that_can_answer(client) -> None:
    body = {"question": "Am I free tomorrow at 4?", "tz": "Asia/Kolkata"}
    old = (await client.post("/v1/ask", json=body)).json()
    assert old["plan"] is None and old["answer"]
    new = (await client.post("/v1/ask", json=body | {"can": ["plan"]})).json()
    assert new["plan"]["time"] == "16:00" and new["plan"]["days"] == 1
    assert new["answer"] == "" and new["provider"] == "none"
    other = await client.post("/v1/ask", json={"question": "What did I promise?", "can": ["plan"]})
    assert other.json()["plan"] is None


# --- aloud -----------------------------------------------------------------------

USER = User(id="u1", email="a@b.c", password_hash="x", display_name="Manan", tz="Asia/Kolkata")


def day(ahead: int = 2) -> str:
    return (dt.datetime.now(IST) + dt.timedelta(days=ahead)).date().isoformat()


async def talk(container, name: str, args: dict, phone=None, **how):
    """One tool call, and a phone that answers `plan` with `phone`."""
    sent, screen, replies = [], [], asyncio.Queue()
    answered = asyncio.Event()

    class Model:
        async def send(self, raw: str) -> None:
            sent.append(json.loads(raw))
            if "toolResponse" in sent[-1]:
                answered.set()

        async def recv(self) -> str:
            return json.dumps({"setupComplete": {}})

        async def __aiter__(self):
            yield json.dumps({"toolCall": {"functionCalls": [{"id": "c", "name": name, "args": args}]}})
            await asyncio.sleep(30)

    @asynccontextmanager
    async def connect():
        yield Model()

    async def send(message) -> None:
        screen.append(message)
        if isinstance(message, dict) and message["type"] == "plan" and phone is not None:
            await replies.put(json.dumps({"type": "plan", "id": message["id"], **phone}))

    async def receive():
        get, over = asyncio.ensure_future(replies.get()), asyncio.ensure_future(answered.wait())
        await asyncio.wait({get, over}, return_when=asyncio.FIRST_COMPLETED)
        return get.result() if get.done() else None

    await container.live_service.converse(
        USER, receive, send, connect=connect, **{"may_decide": True, "sees_plan": True, **how}
    )
    tools = [t["name"] for t in sent[0]["setup"]["tools"][0]["functionDeclarations"]]
    [reply] = next(m for m in sent if "toolResponse" in m)["toolResponse"]["functionResponses"]
    return reply["response"], [m for m in screen if isinstance(m, dict) and m["type"] == "plan"], tools


async def test_the_phone_is_asked_and_its_answer_is_what_is_said(container) -> None:
    args = {"date": day(), "time": "16:00"}
    said, [question], tools = await talk(container, "check_plan", args, {"text": "Nothing is booked."})
    assert said == {"result": "Nothing is booked."}
    assert "check_plan" in tools
    assert {k: question[k] for k in ("date", "days", "time", "minutes")} == {
        "date": day(), "days": 1, "time": "16:00", "minutes": None,
    }


async def test_an_older_app_is_never_asked(container) -> None:
    said, questions, tools = await talk(container, "check_plan", {"date": day()}, sees_plan=False)
    assert "error" in said and questions == [] and "check_plan" not in tools


@pytest.mark.parametrize("phone", [None, {"failed": True}, {"text": 7}])
async def test_a_phone_that_cannot_say_is_owned_up_to(container, monkeypatch, phone) -> None:
    monkeypatch.setattr(live, "PHONE_SECONDS", 0.05)
    said, _, _ = await talk(container, "check_plan", {"date": day()}, phone)
    assert "cannot see their calendar" in said["error"]


async def test_nonsense_and_past_days_do_not_reach_the_phone(container) -> None:
    for args in ({"date": "kal"}, {"date": day(), "time": "4 pm"}, {"date": day(-3)}, {}):
        said, questions, _ = await talk(container, "check_plan", args, {"text": "x"})
        assert "error" in said and questions == []


async def test_a_taken_hour_is_said_before_the_question(container) -> None:
    clash = {"text": "…", "overlaps": "Team call", "other": "Nothing is booked at 5:00 pm."}
    args = {"title": "Dentist", "date": day(), "time": "16:00"}
    said, [question], _ = await talk(container, "propose_reminder", args, clash)
    assert question["title"] == "Dentist"
    assert said["say_first"] == "That overlaps Team call."
    assert said["if_they_want_another_time"] == clash["other"]
    # What a yes answers is unchanged, and still says the hour itself.
    assert "Dentist" in said["say_exactly"] and "4 in the afternoon" in said["say_exactly"]
    assert "Team call" not in said["say_exactly"]
    [action] = await container.actions_repo.list(user_id="u1")
    assert action.status is ActionStatus.PROPOSED


async def test_nothing_in_the_way_or_no_answer_changes_nothing(container, monkeypatch) -> None:
    monkeypatch.setattr(live, "PHONE_SECONDS", 0.05)
    args = {"title": "Dentist", "date": day(), "time": "16:00"}
    for phone in ({"text": "Nothing is booked.", "overlaps": None}, None):
        said, _, _ = await talk(container, "propose_reminder", args, phone)
        assert "say_first" not in said and "say_exactly" in said
    said, questions, _ = await talk(container, "propose_reminder", {"title": "Milk", "date": day()}, {"text": "x"})
    assert questions == [] and "say_exactly" in said
