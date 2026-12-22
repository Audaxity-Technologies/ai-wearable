"""Context across chunks and conversations.

Three gaps, each closed here:
- a name heard in one segment was unknown to the transcriber in the next;
- a two-hour meeting was read by the model in one call;
- "push it to Monday" about an earlier conversation became a second task.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid

import pytest
from httpx import AsyncClient

from app.container import Container
from app.core.time_utils import utc_now
from app.models.analysis import (
    AnalysisItem,
    ConversationAnalysis,
    DateResolution,
    DueDate,
    SpeechAct,
)
from app.models.tasks import Task
from app.services.analysis import (
    WINDOW_CHARS,
    AnalysisService,
    split_windows,
)
from app.services.llm.fake_driver import DEFAULT_ANALYSIS, FakeLLMDriver
from app.services.transcription.fake_driver import FakeTranscriptionDriver
from app.services.transcription.gemini_driver import GeminiTranscriptionDriver
from app.services.transcription.vocabulary import (
    MAX_TERMS,
    heard_names,
    segment_vocabulary,
)
from tests.test_analysis import TRANSCRIPT, make_session

# --- 1. names carried between segments ---------------------------------------


def test_names_are_proper_nouns_in_mid_sentence() -> None:
    names = heard_names(["We met Pulkit and then asked Rohan. Friday works for me."])
    assert set(names) == {"Pulkit", "Rohan"}  # not "We", not "Friday"


def test_the_most_recent_segment_comes_first() -> None:
    names = heard_names(["I called Asha today.", "Then I saw Vikram there."])
    assert names[0] == "Vikram"


def test_vocabulary_puts_this_conversation_first_and_is_capped() -> None:
    terms = segment_vocabulary(
        earlier_texts=["I told Pulkit yesterday."],
        known_names=["Maa", "Pulkit", *[f"Person{i}" for i in range(2000)]],
    )
    assert terms[0] == "Pulkit"
    assert terms.count("Pulkit") == 1
    assert len(terms) == MAX_TERMS


def test_gemini_is_sent_the_terms() -> None:
    driver = GeminiTranscriptionDriver(api_key="k", vocabulary=("Fixed",))
    config = driver._transcription_config(("Pulkit", "Fixed"))
    assert config["custom_vocabulary"] == ["Pulkit", "Fixed"]
    assert "custom_vocabulary" not in GeminiTranscriptionDriver(
        api_key="k"
    )._transcription_config()


@pytest.fixture
def driver() -> FakeTranscriptionDriver:
    return FakeTranscriptionDriver(lines=["Tomorrow I will call Pulkit about the venue."])


async def test_the_next_segment_hears_names_from_the_last(
    client: AsyncClient,
    container: Container,
    driver: FakeTranscriptionDriver,
    wav_bytes: bytes,
) -> None:
    opened = await client.post(
        "/v1/sessions", json={"tz": "Asia/Kolkata"}, params={"user_id": "dev-user"}
    )
    session_id = opened.json()["id"]
    for seq in range(2):
        response = await client.post(
            "/v1/ingest/audio",
            data={
                "segment_id": str(uuid.uuid4()),
                "session_id": session_id,
                "seq": str(seq),
                "started_at": utc_now().isoformat(),
                "duration_s": "30",
            },
            files={"file": ("a.wav", wav_bytes, "audio/wav")},
            params={"user_id": "dev-user"},
        )
        assert response.status_code == 202
        await container.pipeline.drain()

    assert "Pulkit" not in driver.vocabularies[0]
    assert "Pulkit" in driver.vocabularies[1]


# --- 2. long conversations read in windows -----------------------------------


def test_windows_keep_every_line_and_respect_the_limit() -> None:
    lines = [f"Line {i}: " + "word " * 60 for i in range(400)]
    transcript = "\n".join(lines)
    windows = split_windows(transcript)
    assert len(windows) > 1
    assert all(len(window) <= WINDOW_CHARS for window in windows)
    kept = "\n".join(windows).split("\n")
    assert kept == [line.strip() for line in lines]


def test_one_very_long_line_is_cut_at_a_sentence() -> None:
    line = "This is a sentence. " * 2000
    windows = split_windows(line, limit=1000)
    assert all(len(window) <= 1000 for window in windows)
    assert all(window.endswith(".") for window in windows[:-1])


async def test_a_long_meeting_is_read_in_windows_with_context() -> None:
    llm = FakeLLMDriver()
    transcript = "\n".join([TRANSCRIPT] * 120)  # ~33k characters
    result = await AnalysisService(driver=llm).analyze(make_session(transcript))

    prompts = [user for _system, user in llm.calls]
    assert len(prompts) >= 2
    assert "EARLIER IN THIS SAME CONVERSATION" not in prompts[0]
    assert "EARLIER IN THIS SAME CONVERSATION" in prompts[1]
    # The second window is told what the first already noted.
    first_title = DEFAULT_ANALYSIS["items"][0]["title"]
    assert first_title in prompts[1]
    # Every window found the same four things; they are kept once.
    assert len(result.items) == len(DEFAULT_ANALYSIS["items"])
    assert not result.degraded


async def test_one_failed_window_is_named_not_hidden() -> None:
    good = json.dumps(DEFAULT_ANALYSIS)
    llm = FakeLLMDriver(responses=[good, "not json", "still not json", good])
    transcript = "\n".join([TRANSCRIPT] * 120)
    result = await AnalysisService(driver=llm).analyze(make_session(transcript))
    assert not result.degraded
    assert result.degraded_reason and "could not be analysed" in result.degraded_reason
    assert result.items


async def test_a_short_conversation_prompt_is_unchanged() -> None:
    llm = FakeLLMDriver()
    await AnalysisService(driver=llm).analyze(make_session())
    (_system, user), = llm.calls[:1]
    assert "EARLIER IN THIS SAME CONVERSATION" not in user
    assert "ALREADY OPEN" not in user
    assert user.endswith("----------\n\nReturn the JSON object now.\n")


# --- 3. open tasks shown, and a change attaches to the right one -------------


async def test_open_tasks_are_shown_to_the_model() -> None:
    llm = FakeLLMDriver()
    await AnalysisService(driver=llm).analyze(
        make_session(), open_items=['"Send hotel booking to Rohan" (due 2026-12-25)']
    )
    user = llm.calls[0][1]
    assert "ALREADY OPEN FROM EARLIER CONVERSATIONS" in user
    assert '"Send hotel booking to Rohan" (due 2026-12-25)' in user


def _task(container: Container, title: str, due: dt.date) -> Task:
    return Task(
        user_id="dev-user",
        title=title,
        owner="self",
        act=SpeechAct.COMMITMENT,
        due_date=due,
        due_resolution=DateResolution.CONFIDENT,
        dedupe_key=f"key-{title}",
    )


async def test_only_related_open_tasks_are_offered(container: Container) -> None:
    await container.tasks_repo.put(
        _task(container, "Send hotel booking to Rohan", dt.date(2026, 12, 25))
    )
    await container.tasks_repo.put(
        _task(container, "Renew car insurance", dt.date(2026, 12, 30))
    )
    offered = await container.task_service.open_titles_for(
        "dev-user", "Rohan said the hotel booking can wait until Monday"
    )
    assert offered == ['"Send hotel booking to Rohan" (due 2026-12-25)']


async def test_a_moved_deadline_attaches_to_the_existing_task(
    container: Container,
) -> None:
    original = _task(container, "Send hotel booking to Rohan", dt.date(2026, 12, 25))
    await container.tasks_repo.put(original)

    session = make_session("Rohan, I'll send the hotel booking on Monday instead.")
    session.user_id = "dev-user"
    analysis = ConversationAnalysis(
        id=session.id,
        session_id=session.id,
        items=[
            AnalysisItem(
                title="Send hotel booking on Monday",
                act=SpeechAct.COMMITMENT,
                owner="self",
                source_quote="I'll send the hotel booking on Monday instead",
                due=DueDate(
                    raw="Monday",
                    date=dt.date(2026, 12, 28),
                    resolution=DateResolution.CONFIDENT,
                ),
                confidence=0.9,
                supersedes="Send hotel booking to Rohan",
            )
        ],
    )
    await container.task_service.create_from_analysis(session, analysis)

    tasks = await container.tasks_repo.list(user_id="dev-user")
    assert len(tasks) == 1, "the change must not become a second task"
    (task,) = tasks
    assert task.id == original.id
    assert "I'll send the hotel booking on Monday instead" in task.source_quotes
    # The confident date is not moved silently: memory raises the conflict.
    assert task.due_date == dt.date(2026, 12, 25)


# --- 4. a moved date becomes an approval, and approving moves it -------------


def _moved_analysis(session, title: str, new: dt.date) -> ConversationAnalysis:
    return ConversationAnalysis(
        id=session.id,
        session_id=session.id,
        items=[
            AnalysisItem(
                title="Book offsite venue",
                # As seen live: the change read as a decision, not a new
                # commitment, so no task came of it and the move was lost.
                act=SpeechAct.DECISION,
                owner="self",
                source_quote="I will do it on Saturday instead of Thursday",
                due=DueDate(raw="Saturday", date=new, resolution=DateResolution.CONFIDENT),
                confidence=0.9,
                supersedes=title,
            )
        ],
    )


async def test_a_moved_date_is_proposed_not_applied(container: Container) -> None:
    task = _task(container, "Book the venue for the offsite", dt.date(2026, 12, 24))
    await container.tasks_repo.put(task)
    session = make_session("I will do it on Saturday instead of Thursday.")
    session.user_id = "dev-user"
    analysis = _moved_analysis(session, task.title, dt.date(2026, 12, 26))

    moves = await container.task_service.moves_in(session, analysis)
    actions = await container.action_engine.propose_moves(session, moves)

    (action,) = actions
    assert action.task_id == task.id
    assert action.payload["kind"] == "reschedule"
    assert action.payload["date"] == "2026-12-26"
    assert action.payload["previous_date"] == "2026-12-24"
    assert "Sat, 26 Dec" in action.reason and "Thu, 24 Dec" in action.reason
    # Nothing moves until the user says so.
    assert (await container.tasks_repo.get(task.id)).due_date == dt.date(2026, 12, 24)

    # Hearing it again does not ask twice.
    again = await container.action_engine.propose_moves(
        session, await container.task_service.moves_in(session, analysis)
    )
    assert again == []

    await container.approval_service.approve(action.id, user_id="dev-user")
    assert (await container.tasks_repo.get(task.id)).due_date == dt.date(2026, 12, 26)


async def test_the_same_date_said_again_is_not_a_move(container: Container) -> None:
    task = _task(container, "Book the venue for the offsite", dt.date(2026, 12, 24))
    await container.tasks_repo.put(task)
    session = make_session("Still Thursday for the venue.")
    session.user_id = "dev-user"
    analysis = _moved_analysis(session, task.title, dt.date(2026, 12, 24))
    assert await container.task_service.moves_in(session, analysis) == []
