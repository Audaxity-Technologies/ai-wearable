"""Whose promise is it - for somebody who never opened the People screen."""

from __future__ import annotations

import datetime as dt

import pytest

from app.models.analysis import RawItem, SpeechAct
from app.models.people import Person
from app.models.tasks import Task
from app.models.users import User
from app.services.day import _is_mine


@pytest.fixture
async def me(container) -> User:
    user = User(id="u1", email="a@b.c", password_hash="x", display_name="Arjun Mehra", tz="Asia/Kolkata")
    await container.users_repo.put(user)
    for name in ("Arjun", "Vikram"):
        await container.people_repo.put(Person(id=name, user_id="u1", canonical_name=name))
    for owner, title in (("Arjun", "Book tickets"), ("Vikram", "Find a hotel")):
        await container.tasks_repo.put(Task(
            user_id="u1", title=title, act="commitment", owner=owner, owner_person_id=owner,
            source_session_id="s", source_quote=title,
        ))
    return user


async def test_your_own_promises_are_not_owed_to_you(container, me):
    ledger = await container.task_service.open_loops(user_id="u1")
    assert [x.title for x in ledger.owed_by_me] == ["Book tickets"]
    assert [x.title for x in ledger.owed_to_me] == ["Find a hotel"]
    # Read from the name, never written down as if they had said so.
    assert not (await container.people_repo.get("Arjun")).is_self


async def test_what_they_say_about_themselves_wins(container, me):
    await container.person_service.set_self("Arjun", False)
    assert await container.person_service.self_person("u1") is None
    await container.person_service.set_self("Vikram", True)
    assert (await container.person_service.self_person("u1")).id == "Vikram"


async def test_two_people_with_the_name_means_we_do_not_know(container, me):
    await container.people_repo.put(Person(user_id="u1", canonical_name="arjun"))
    assert await container.person_service.self_person("u1") is None


def test_unknown_stays_yours_until_we_know_who_you_are():
    assert _is_mine("Vikram", set())
    assert not _is_mine("Vikram", {"arjun"})
    assert _is_mine("unknown", {"arjun"}) and _is_mine("Arjun", {"arjun"})


async def test_a_hindi_sentence_is_found_in_english_and_by_due_day(container, me):
    from app.models.utterances import Utterance

    at = dt.datetime(2026, 12, 16, 15, 0, tzinfo=dt.UTC)
    surgery = "पापा की घुटने की सर्जरी 14 जनवरी को है।"
    test = "मैं कल सुबह 9 बजे ब्लड टेस्ट बुक कर दूंगा।"
    for n, text in enumerate((surgery, test)):
        await container.utterances_repo.put(Utterance(
            user_id="u1", session_id="s1", segment_id="g", seq=n, text=text, started_at=at, ended_at=at))
    await container.tasks_repo.put(Task(
        user_id="u1", title="Book the test", act="commitment", owner="Arjun", due_date=dt.date(2026, 12, 18),
        source_session_id="s1", source_quote=test, source_quotes=[test]))
    parser, now = container.question_parser, dt.datetime(2026, 12, 17, 20, 0, tzinfo=dt.UTC).astimezone(dt.timezone(dt.timedelta(hours=1)))

    async def first(question):
        plan = await parser.parse(question, user_id="u1", now=now)
        rows = (await parser.run(plan, user_id="u1")).utterances
        return [r["text"] for r in rows], plan

    for question in ("when is dad's knee surgery", "Papa ki surgery kab hai?"):
        assert (await first(question))[0][0] == surgery, question
    rows, plan = await first("Kal kya karna hai?")
    assert rows == [test] and plan.terms == [] and "due 18 Dec" in plan.describe()


def test_an_unknown_label_costs_the_label_not_the_conversation():
    assert RawItem(title="x", act="information", source_quote="x").act is SpeechAct.DISCUSSION


def test_what_is_due_is_listed_in_the_language_asked():
    from app.services.chat import due_list

    rows = [{"item_title": "Send the budget"}, {"item_title": "Send the budget"}]
    assert due_list("Kal kya karna hai?", "18 Dec", rows) == (
        "18 Dec tak yeh karna hai:\n• Send the budget"
    )
    assert due_list("what is due tomorrow?", "18 Dec", rows).startswith("Due 18 Dec:")


async def test_settling_a_time_in_approvals_settles_the_task(container, me):
    from app.models.actions import Action, ActionType
    from app.models.analysis import DateResolution

    async def case(resolution, due):
        task = Task(user_id="u1", title="Call", act="commitment", owner="Arjun", due_date=due,
                    due_resolution=resolution, source_session_id="s", source_quote="q")
        await container.tasks_repo.put(task)
        action = Action(user_id="u1", type=ActionType.REMINDER, title="Call", reason="r", task_id=task.id,
                        source_session_id="s", source_quote="q", payload={"tz": "Asia/Kolkata"})
        await container.actions_repo.put(action)
        await container.approval_service.edit(action.id, date=dt.date(2099, 1, 2), time=dt.time(14))
        return await container.tasks_repo.get(task.id)

    settled = await case(DateResolution.AMBIGUOUS, dt.date(2026, 1, 1))
    assert (settled.due_date, settled.due_time) == (dt.date(2099, 1, 2), dt.time(14))
    assert not settled.needs_clarification
    late = await case(DateResolution.CONFIDENT, dt.date(2026, 1, 1))
    assert late.due_date == dt.date(2026, 1, 1)
