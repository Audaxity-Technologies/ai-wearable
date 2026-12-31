"""Drafted messages after a talk: who they go to, and what they may say."""

from __future__ import annotations

import asyncio
import datetime as dt
import json

import pytest

from app.models.actions import Action, ActionStatus, ActionType
from app.models.analysis import (
    AnalysisItem,
    ConversationAnalysis,
    DateResolution,
    DueDate,
    Participant,
    SpeechAct,
)
from app.models.domain import Job, Session
from app.models.feedback import FeedbackRequest
from app.models.status import JobStatus, JobType, SessionStatus
from app.models.users import User
from app.services.briefing import BriefingService

DECK = AnalysisItem(
    title="Send Rahul the deck",
    act=SpeechAct.COMMITMENT,
    owner="Manan",
    source_quote="I'll send you the deck by Friday.",
    due=DueDate(
        raw="by Friday",
        date=dt.date(2026, 12, 18),
        time=dt.time(17, 0),
        resolution=DateResolution.CONFIDENT,
    ),
    confidence=0.9,
)


def talk(*items: AnalysisItem, people=(("Manan", True), ("Rahul", True))):
    return ConversationAnalysis(
        id="s1",
        session_id="s1",
        participants=[Participant(name=n, speaking=s) for n, s in people],
        items=list(items) or [DECK],
    )


def reply(to="Rahul", text="Hi Rahul, I'll send the deck by Friday.", items=(1,)) -> str:
    return json.dumps({"messages": [{"to": to, "text": text, "items": list(items)}]})


@pytest.fixture
async def session(container):
    await container.users_repo.put(
        User(id="u1", email="m@a.com", password_hash="x", display_name="Manan Dudeja")
    )
    made = Session(
        id="s1",
        user_id="u1",
        tz="Asia/Kolkata",
        started_at=dt.datetime(2026, 12, 16, 9, tzinfo=dt.UTC),
    )
    await container.sessions_repo.put(made)
    return made


async def draft(container, llm, session, response, analysis=None):
    llm._responses = [response]  # noqa: SLF001
    return await container.pipeline._follow_ups.propose(  # noqa: SLF001
        session, analysis or talk()
    )


async def test_a_promise_becomes_a_message_waiting_for_approval(container, llm, session):
    [action] = await draft(container, llm, session, reply())
    assert action.type is ActionType.MESSAGE
    assert action.status is ActionStatus.PROPOSED
    assert action.payload["to"] == "Rahul"
    assert action.payload["message"] == "Hi Rahul, I'll send the deck by Friday."
    assert action.source_quote == DECK.source_quote
    prompt = llm.calls[-1][1]
    assert "who took it on: you" in prompt
    assert "- Rahul (was there)" in prompt
    assert "- Manan" not in prompt


@pytest.mark.parametrize(
    "response",
    [
        reply(to="Manan"),
        reply(to="Priya"),
        reply(items=[]),
        reply(items=[9]),
        reply(text="Hi Rahul, I'll send the deck and the 40 page report."),
        reply(text="Hi Rahul, I'll send the deck by Monday."),
        reply(text="Hi Rahul, I'll send the deck tomorrow."),
        reply(text="Hi Rahul, I'll send the deck and I'll share the pricing sheet."),
        reply(text=" "),
        "not json",
    ],
    ids=["to-self", "stranger", "uncited", "invented-item", "invented-number", "invented-day", "tomorrow",
         "two-promises-one-mine", "blank", "junk"],
)
async def test_what_cannot_be_stood_behind_is_not_shown(container, llm, session, response):
    assert await draft(container, llm, session, response) == []


async def test_a_time_may_be_said_the_way_people_say_it(container, llm, session):
    text = "Hi Rahul, the deck will be with you by 5 pm on Friday the 18th."
    assert len(await draft(container, llm, session, reply(text=text))) == 1


async def test_someone_only_mentioned_needs_an_item_that_names_them(container, llm, session):
    people = (("Manan", True), ("Rahul", False))
    errand = DECK.model_copy(
        update={"title": "Book the cab", "source_quote": "I'll book the cab by Friday."}
    )
    assert await draft(container, llm, session, reply(), talk(errand, people=people)) == []
    assert len(await draft(container, llm, session, reply(), talk(people=people))) == 1


async def test_a_note_to_self_can_reach_someone_already_known(container, llm, session):
    alone = talk(DECK.model_copy(update={"owner": "self"}), people=(("self", True),))
    assert await draft(container, llm, session, reply(), alone) == []
    await container.person_service.resolve_or_create("u1", "Rahul")
    assert len(await draft(container, llm, session, reply(), alone)) == 1
    assert "who took it on: you" in llm.calls[-1][1]


async def test_an_unclear_speaker_is_told_to_the_model_not_guessed(container, llm, session):
    unsure = DECK.model_copy(update={"owner": "self"})
    await draft(container, llm, session, reply(), talk(unsure))
    assert "who took it on: unclear" in llm.calls[-1][1]


@pytest.mark.parametrize(
    "text",
    ["Hi Rahul, I'll send the deck.", "Hi Rahul, main deck bhej dunga.", "राहुल, मैं डेक भेज दूंगा।"],
)
async def test_an_unclear_promise_is_never_made_the_users(container, llm, session, text):
    unsure = DECK.model_copy(update={"owner": "self"})
    assert await draft(container, llm, session, reply(text=text), talk(unsure)) == []


async def test_a_refused_draft_gets_one_rewrite(container, llm, session):
    llm._responses = [  # noqa: SLF001
        reply(text="Hi Rahul, I'll send the deck tomorrow."),
        reply(text="Hi Rahul, I'll send the deck by Friday."),
    ]
    [action] = await container.pipeline._follow_ups.propose(session, talk())  # noqa: SLF001
    assert action.payload["message"].endswith("by Friday.")
    assert "use the weekday" in llm.calls[-1][1]
    assert len(llm.calls) == 2


async def test_nobody_to_write_to_costs_no_model_call(container, llm, session):
    assert await draft(container, llm, session, reply(), talk(people=(("Manan", True),))) == []
    question = DECK.model_copy(update={"act": SpeechAct.QUESTION})
    assert await draft(container, llm, session, reply(), talk(question)) == []
    assert llm.calls == []


async def test_without_the_users_name_nothing_is_drafted(container, llm, session):
    stranger = session.model_copy(update={"user_id": "nobody"})
    assert await draft(container, llm, stranger, reply()) == []
    assert llm.calls == []


async def test_analysing_a_talk_again_does_not_draft_it_again(container, llm, session):
    await draft(container, llm, session, reply())
    calls = len(llm.calls)
    assert await draft(container, llm, session, reply()) == []
    assert len(llm.calls) == calls


async def test_a_message_written_meanwhile_is_the_only_one(container, llm, session, monkeypatch):
    """The user asked to move it while "I'll see you then" was being drafted."""
    service = container.pipeline._follow_ups  # noqa: SLF001
    ask = service._ask  # noqa: SLF001

    async def slowly(prompt, session_id):
        await container.actions_repo.put(Action(
            user_id="u1", type=ActionType.MESSAGE, title="Message to Rahul", reason="r",
            payload={"to": "Rahul"}, source_session_id="s1", source_quote="",
        ))
        return await ask(prompt, session_id)

    monkeypatch.setattr(service, "_ask", slowly)
    assert await draft(container, llm, session, reply()) == []
    assert len(await container.actions_repo.list(user_id="u1")) == 1


async def test_a_conversation_deleted_meanwhile_leaves_no_message(container, llm, session):
    await container.sessions_repo.delete("s1")
    assert await draft(container, llm, session, reply()) == []
    assert await container.actions_repo.list(user_id="u1") == []


async def test_drafts_follow_what_the_user_asked_for(container, llm, session):
    await container.feedback_service.record(
        FeedbackRequest(target="draft", rating="down", note="Say thanks at the end"),
        user_id="u1",
    )
    await draft(container, llm, session, reply())
    assert "Say thanks at the end" in llm.calls[-1][1]


async def test_the_text_can_be_edited_then_marked_sent_once(client, container, llm, session):
    [action] = await draft(container, llm, session, reply())
    url = f"/v1/actions/{action.id}"
    edited = await client.patch(url, params={"user_id": "u1"}, json={"message": "Deck on Friday!"})
    assert edited.json()["payload"]["message"] == "Deck on Friday!"
    assert (await client.patch(url, params={"user_id": "u1"}, json={"message": "  "})).status_code == 422
    stranger = await client.post(f"{url}/approve", params={"user_id": "u2"})
    assert stranger.status_code == 404
    sent = (await client.post(f"{url}/approve", params={"user_id": "u1"})).json()
    assert sent["status"] == "executed"
    assert sent["execution_result"] == "You sent this to Rahul from your phone."


async def test_the_notification_names_the_person(container, llm, session):
    drafts = await draft(container, llm, session, reply())
    title, body = BriefingService._describe(1, drafts)  # noqa: SLF001
    assert title == "A message to Rahul is ready"
    assert "Send Rahul the deck" in body


async def test_a_rate_limited_draft_is_retried_and_harms_nothing(container, llm, session):
    await container.analyses_repo.put(talk())
    llm._responses, llm._fail = [reply()], True  # noqa: SLF001
    job = Job(type=JobType.DRAFT_FOLLOW_UPS, session_id="s1")
    await container.pipeline._enqueue(job)  # noqa: SLF001
    await container.pipeline.drain()
    failed = await container.jobs_repo.get(job.id)
    assert (failed.status, failed.attempts) == (JobStatus.FAILED, 3)
    assert (await container.sessions_repo.get("s1")).status is not SessionStatus.FAILED

    llm._fail = False  # noqa: SLF001
    await container.pipeline._enqueue(  # noqa: SLF001
        Job(type=JobType.DRAFT_FOLLOW_UPS, session_id="s1")
    )
    await container.pipeline.drain()
    assert len(await container.actions_repo.list(user_id="u1")) == 1


async def test_waiting_for_a_rate_limit_does_not_hold_up_the_queue(container, llm, session):
    await container.analyses_repo.put(talk())
    container.pipeline._retry_backoff_s = 2.0  # noqa: SLF001
    llm._fail = True  # noqa: SLF001
    job = Job(type=JobType.DRAFT_FOLLOW_UPS, session_id="s1")
    await container.pipeline._enqueue(job)  # noqa: SLF001
    async with asyncio.timeout(1):
        await container.pipeline.drain()
    assert (await container.jobs_repo.get(job.id)).status is JobStatus.PENDING
