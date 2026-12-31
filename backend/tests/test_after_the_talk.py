"""What you can do with a conversation once it is captured: questions that fit
it, reminders that can be removed, and being told the notes are ready."""

from __future__ import annotations

import datetime as dt

from httpx import AsyncClient

from app.container import Container
from app.core.time_utils import utc_now
from app.models.actions import Action, ActionStatus, ActionType
from app.models.analysis import (
    AnalysisItem,
    ConversationAnalysis,
    Note,
    Participant,
    SpeechAct,
)
from app.models.tasks import TaskStatus
from app.services.conversation_ask import SUGGESTED, suggest
from tests.test_context_fixes import _task, make_session

EMAIL = "Draft a follow-up email based on what was discussed."
DUE = dt.date(2026, 12, 24)


def _analysis(session_id: str = "s1", **fields) -> ConversationAnalysis:
    return ConversationAnalysis(id=session_id, session_id=session_id, **fields)


def _item(title: str, act: SpeechAct, quote: str = "q") -> AnalysisItem:
    return AnalysisItem(title=title, act=act, owner="self", source_quote=quote, confidence=0.9)


# --- questions that fit --------------------------------------------------------


def test_a_meeting_is_offered_the_person_and_the_decisions() -> None:
    got = suggest(
        _analysis(
            kind="meeting",
            participants=[Participant(name="Manan"), Participant(name="Priya")],
            items=[_item("Go with option B", SpeechAct.DECISION)],
        ),
        self_names=["Manan Dudeja"],
    )
    assert got[0] == "Draft a WhatsApp message to Priya."
    assert "What did we decide?" in got and EMAIL in got
    assert not any("Manan" in prompt for prompt in got)
    assert len(got) <= 5


def test_nothing_is_offered_that_the_conversation_cannot_answer() -> None:
    got = suggest(_analysis(participants=[Participant(name="Pulkit", speaking=False)]))
    assert "What did we decide?" not in got
    assert not any("Pulkit" in prompt for prompt in got)  # mentioned, not there


def test_a_lecture_is_for_learning_and_a_failed_summary_gets_the_basics() -> None:
    lecture = suggest(_analysis(kind="learning"))
    assert "Quiz me on this." in lecture and EMAIL not in lecture
    assert suggest(None) == suggest(_analysis(degraded=True)) == list(SUGGESTED)


# --- removing a reminder ---------------------------------------------------------


async def test_removing_a_task_withdraws_what_waited_for_approval(
    client: AsyncClient, container: Container
) -> None:
    task = _task(container, "Call Rohan", DUE)
    await container.tasks_repo.put(task)
    action = Action(
        user_id="dev-user",
        type=ActionType.REMINDER,
        title="Call Rohan",
        reason="You said so",
        source_session_id="s1",
        source_quote="I'll call Rohan",
        task_id=task.id,
    )
    await container.actions_repo.put(action)

    gone = await client.patch(f"/v1/tasks/{task.id}", json={"status": "cancelled"})
    assert gone.status_code == 200, gone.text
    listed = await client.get("/v1/tasks", params={"status": "pending"})
    assert listed.json()["tasks"] == []
    assert (await client.get("/v1/actions/pending")).json()["actions"] == []
    assert (await container.actions_repo.get(action.id)).status is ActionStatus.REJECTED


async def test_reading_the_same_talk_again_does_not_bring_a_task_back(
    container: Container,
) -> None:
    session = make_session("I'll call Rohan about the venue.")
    analysis = _analysis(
        session.id, items=[_item("Call Rohan about the venue", SpeechAct.COMMITMENT)]
    )
    [task] = await container.task_service.create_from_analysis(session, analysis)
    await container.task_service.update(task.id, status=TaskStatus.CANCELLED)

    assert await container.task_service.create_from_analysis(session, analysis) == []

    later = make_session("I'll call Rohan about the venue.")
    later.user_id = session.user_id
    again = _analysis(later.id, items=analysis.items)
    assert len(await container.task_service.create_from_analysis(later, again)) == 1


async def test_somebody_elses_task_is_not_found(
    client: AsyncClient, container: Container
) -> None:
    task = _task(container, "Private thing", DUE)
    await container.tasks_repo.put(task)
    other = {"user_id": "someone-else"}
    path = f"/v1/tasks/{task.id}"
    assert (await client.get(path, params=other)).status_code == 404
    changed = await client.patch(path, params=other, json={"status": "done"})
    assert changed.status_code == 404
    answered = await client.post(f"{path}/review", params=other, json={"answer": "done"})
    assert answered.status_code == 404
    assert (await container.tasks_repo.get(task.id)).status is TaskStatus.PENDING


# --- notes ready -------------------------------------------------------------------


async def test_notes_with_nothing_to_approve_still_say_they_are_ready(
    client: AsyncClient, container: Container
) -> None:
    session = make_session("We agreed on option B.")
    await container.sessions_repo.put(session)
    me = {"user_id": session.user_id, "after": utc_now().isoformat()}
    notify = container.briefing_service.notify_notes_ready

    await notify(session, _analysis(session.id))  # small talk stays silent
    await notify(session, _analysis(session.id, degraded=True, notes=[Note(heading="x")]))
    assert (await client.get("/v1/notices", params=me)).json()["notices"] == []

    analysis = _analysis(
        session.id,
        title="Secret pricing",
        items=[_item("Go with option B", SpeechAct.DECISION)],
        notes=[Note(heading="Pricing"), Note(heading="Launch")],
    )
    await notify(session, analysis)
    [notice] = (await client.get("/v1/notices", params=me)).json()["notices"]
    assert notice["body"].startswith("1 decision and 2 topics of notes.")
    assert notice["route"] == f"/conversation/{session.id}"
    assert "pricing" not in (notice["title"] + notice["body"]).lower()
