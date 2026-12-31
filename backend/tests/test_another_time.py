""" "Could we do half past five instead?": who it is to, and what it says."""

from __future__ import annotations

import datetime as dt

import pytest

from app.models.actions import Action, ActionStatus, ActionType
from app.models.analysis import ConversationAnalysis, DateResolution, Participant, SpeechAct
from app.models.domain import Session
from app.models.tasks import Task
from app.models.users import User
from app.services.actions import action_dedupe_key
from app.services.another_time import write
from app.services.query import Language

DAY = dt.date(2026, 12, 31)
WAS = (DAY, dt.time(16))
TIMES = [(DAY, dt.time(17, 30)), (dt.date(2027, 1, 1), dt.time(16))]
BODY = {"times": [{"date": d.isoformat(), "time": f"{t:%H:%M}"} for d, t in TIMES]}


@pytest.mark.parametrize(
    ("language", "said"),
    [
        (Language.ENGLISH, "Hi Priya, I have something else on Thursday 31 December at 4:00 pm. "
                           "Could we do 5:30 pm that day, or Friday 1 January at 4:00 pm?"),
        (Language.HINGLISH, "Hi Priya, Thursday 31 December ko 4:00 pm par mera kuch aur hai. "
                            "Kya hum usi din 5:30 pm ya Friday 1 January ko 4:00 pm par kar sakte hain?"),
        (Language.HINDI, "Hi Priya, गुरुवार 31 दिसंबर को शाम 4:00 बजे मेरा कुछ और तय है। "
                         "क्या हम उसी दिन शाम 5:30 बजे या शुक्रवार 1 जनवरी को शाम 4:00 बजे कर सकते हैं?"),
    ],
)
def test_what_it_says(language: Language, said: str) -> None:
    assert write("Priya Shah", WAS, TIMES, language) == said


def test_with_nobody_known_it_names_nobody() -> None:
    assert write("", WAS, TIMES[:1], Language.ENGLISH).startswith("Hi, I have")


async def talk(container, *people: tuple[str, bool]) -> None:
    await container.users_repo.put(
        User(id="dev-user", email="a@b.c", password_hash="x", display_name="Manan")
    )
    await container.sessions_repo.put(
        Session(id="s1", user_id="dev-user", tz="Asia/Kolkata", started_at=dt.datetime.now(dt.UTC))
    )
    await container.analyses_repo.put(
        ConversationAnalysis(
            id="s1", session_id="s1",
            participants=[Participant(name=n, speaking=s) for n, s in (("Manan", True), *people)],
        )
    )


async def waiting(container, title="Design review", quote="Let's do the review at four.", **more) -> Action:
    return await container.actions_repo.put(Action(**{
        "user_id": "dev-user", "type": ActionType.CALENDAR_EVENT, "title": title, "reason": "r",
        "payload": {"date": DAY.isoformat(), "time": "16:00", "tz": "Asia/Kolkata"},
        "source_session_id": "s1", "source_quote": quote, **more,
    }))


async def ask(client, **body) -> dict:
    reply = await client.post("/v1/actions/another-time", json=BODY | body)
    assert reply.status_code == 200, reply.text
    return reply.json()


@pytest.mark.parametrize(
    ("people", "title", "to"),
    [
        ([("Priya", True)], "Design review", "Priya"),
        # Two were there: naming one would be a guess, unless the item does.
        ([("Priya", True), ("Rahul", True)], "Design review", None),
        ([("Priya", True), ("Rahul", True)], "Review with Rahul", "Rahul"),
        # Talked about, not with, and not what it is about.
        ([("Neha", False)], "Design review", None),
        ([("Neha", False)], "Call Neha", "Neha"),
        ([], "Design review", None),
    ],
)
async def test_who_it_is_to(client, container, people, title, to) -> None:
    await talk(container, *people)
    draft = await ask(client, action_id=(await waiting(container, title)).id)
    assert draft["payload"].get("to") == to
    assert draft["type"] == "message" and draft["status"] == "proposed"
    assert "Design review" not in draft["payload"]["message"]


async def test_nothing_moves_and_a_second_tap_makes_no_second_message(client, container) -> None:
    await talk(container, ("Priya", True))
    item = await waiting(container)
    first = await ask(client, action_id=item.id)
    again = await ask(client, action_id=item.id, times=BODY["times"][1:])
    assert again["id"] == first["id"] and "5:30" not in again["payload"]["message"]
    kept = await container.actions_repo.get(item.id)
    assert kept.payload["time"] == "16:00" and kept.status is ActionStatus.PROPOSED
    # Rewritten by hand: theirs, so it is left alone.
    await client.patch(f"/v1/actions/{first['id']}", json={"message": "Hey, 6?"})
    assert (await ask(client, action_id=item.id))["payload"]["message"] == "Hey, 6?"
    # The task and the action made from it are one thing to move.
    assert len(await container.actions_repo.list(user_id="dev-user")) == 2


@pytest.mark.parametrize(
    ("reason", "edited", "left"),
    [
        ("To put in writing: Design review.", False, 1),
        ("To put in writing: Design review; Send the deck.", False, 2),  # says more than that
        ("To put in writing: Design review.", True, 2),  # theirs now
    ],
)
async def test_the_follow_up_does_not_say_the_opposite(client, container, reason, edited, left) -> None:
    await talk(container, ("Priya", True))
    item = await waiting(container)
    await waiting(
        container, "Message to Priya", type=ActionType.MESSAGE, reason=reason, edited=edited,
        payload={"to": "Priya", "message": "Hi Priya, see you at four."},
        dedupe_key=action_dedupe_key(ActionType.MESSAGE, "Design review", "Priya"),
    )
    draft = await ask(client, action_id=item.id)
    assert "Could we do" in draft["payload"]["message"]
    messages = [a for a in await container.actions_repo.list(user_id="dev-user") if a.type is ActionType.MESSAGE]
    assert len(messages) == left


async def test_a_task_can_be_the_one_to_move(client, container) -> None:
    await talk(container, ("Priya", True))
    await container.tasks_repo.put(Task(
        id="t1", user_id="dev-user", title="Lunch", owner="self", act=SpeechAct.COMMITMENT,
        tz="Asia/Kolkata", due_date=DAY, due_time=dt.time(16), due_resolution=DateResolution.CONFIDENT,
        source_session_ids=["s1"], source_quotes=["Kal 4 baje lunch karte hain, theek hai na?"],
    ))
    draft = await ask(client, task_id="t1")
    assert "Kya hum" in draft["payload"]["message"]


async def test_what_is_refused(client, container) -> None:
    await talk(container)
    item = await waiting(container)
    dayless = await waiting(container, payload={"tz": "Asia/Kolkata"})
    theirs = await waiting(container, user_id="somebody-else")
    same = [{"date": DAY.isoformat(), "time": "16:00"}]
    for body, code in (
        ({"action_id": "nope"}, 404), ({"action_id": theirs.id}, 404), ({"action_id": dayless.id}, 422),
        ({"action_id": item.id, "times": same}, 422), ({"action_id": item.id, "times": []}, 422),
        ({}, 422), ({"action_id": item.id, "task_id": "t"}, 422),
    ):
        assert (await client.post("/v1/actions/another-time", json=BODY | body)).status_code == code, body
