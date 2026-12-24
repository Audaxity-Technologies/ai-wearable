"""What two days of real use got wrong (2026-12-22 and 23), fixed for good.

The extraction rules themselves are measured against a real model by
`scripts/run_eval.py`; these are the parts that live in code.
"""

from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

import pytest

from app.core.dates import resolve_due
from app.models.analysis import (
    AnalysisItem,
    ConversationAnalysis,
    DateResolution,
    DueDate,
    Participant,
    SpeechAct,
    is_placeholder_name,
)
from app.models.domain import JobStatus, JobType, SessionStatus
from app.models.places import CoarsePlace
from app.models.tasks import Task
from app.models.utterances import Utterance
from app.services.meant import fold_alarms, is_example
from app.services.pipeline import RESCUE_AFTER
from app.services.utterances import UtteranceService
from tests.test_analysis_pipeline import record_and_close

NOW = dt.datetime(2026, 12, 23, 13, 5, tzinfo=ZoneInfo("Asia/Kolkata"))


# --- names --------------------------------------------------------------


@pytest.mark.parametrize("name", ["User", "Unknown", "unknown", "Speaker 2", "Speaker", "the user"])
def test_a_placeholder_is_not_a_person(name: str) -> None:
    assert is_placeholder_name(name)


def test_real_names_survive_and_old_records_are_cleaned_on_read() -> None:
    analysis = ConversationAnalysis(
        id="s",
        session_id="s",
        participants=[Participant(name="User"), Participant(name="Pulkit"), Participant(name="Unknown")],
    )
    assert [p.name for p in analysis.participants] == ["Pulkit"]
    task = Task(user_id="u", title="Go for lunch", owner="self", act="commitment", owner_candidates=["User", "Pulkit"])
    assert task.owner_candidates == ["Pulkit"]


# --- places -------------------------------------------------------------


def test_a_house_number_is_not_a_place_name() -> None:
    assert CoarsePlace(label="1 1", locality="Gurugram").describe() == "Gurugram"
    assert CoarsePlace(label="Sector 14", locality="Gurugram").label == "Sector 14"
    assert CoarsePlace(label="हौज़ खास").label == "हौज़ खास"


# --- "ek pachees" -------------------------------------------------------


@pytest.mark.parametrize(
    ("phrase", "clock"),
    [
        ("दोपहर में एक 25 तक", dt.time(13, 25)),
        ("एक 25 तक दोपहर में", dt.time(13, 25)),
        ("subah nau 10 pe", dt.time(9, 10)),
    ],
)
def test_minutes_after_a_spoken_hour(phrase: str, clock: dt.time) -> None:
    assert resolve_due(phrase, NOW).time == clock


def test_no_part_of_day_still_asks() -> None:
    due = resolve_due("एक 25 तक", NOW)
    assert due.time == dt.time(1, 25)
    assert due.resolution is DateResolution.AMBIGUOUS


@pytest.mark.parametrize("phrase", ["दो 25 दिसंबर", "25 दिसंबर", "25 तक"])
def test_a_date_is_not_read_as_a_clock(phrase: str) -> None:
    assert resolve_due(phrase, NOW).time is None


# --- which sentence an item came from -----------------------------------


def _said(index: int, text: str) -> Utterance:
    at = NOW + dt.timedelta(seconds=index)
    return Utterance(
        user_id="u", session_id="s", segment_id="g", seq=index, text=text,
        started_at=at, ended_at=at, offset_start_s=index, offset_end_s=index + 1,
    )


def test_an_item_is_shown_on_the_sentence_that_holds_it() -> None:
    spoken = [_said(0, "What do I tell her?"), _said(1, "I have to ask Asha what she is doing.")]
    analysis = ConversationAnalysis(
        id="s", session_id="s",
        items=[AnalysisItem(
            title="Ask Asha", act=SpeechAct.COMMITMENT, owner="self",
            source_quote="I have to ask Asha what she is doing.",
        )],
    )
    UtteranceService._link_items(spoken, analysis)  # noqa: SLF001
    assert [u.item_title for u in spoken] == [None, "Ask Asha"]


# --- examples, whichever model answered ---------------------------------


@pytest.mark.parametrize(
    ("quote", "transcript"),
    [
        ("जिम जाना है", "जैसे अभी इसको बोलूंगा कि मेरे को 4 बजे याद दिला देना कि जिम जाना है।"),
        ("मैंने 8:30 बजे दवाई लेनी है", "अच्छा। जैसे उसको बोलेगा कि मैंने 8:30 बजे दवाई लेनी है तो वो बजेगा।"),
        ("remind me at 3 to go", "Like if I tell it to remind me at 3 to go, it does."),
        ("call mom", "For example, I say to it call mom and it writes it down."),
    ],
)
def test_an_example_is_not_a_plan(quote: str, transcript: str) -> None:
    assert is_example(quote, transcript)


@pytest.mark.parametrize(
    ("quote", "transcript"),
    [
        # Meant, said near an example, or said again plainly.
        ("मुझे 6 बजे डेंटिस्ट के पास जाना है", "जैसे बोलूंगा कि जिम जाना है। मुझे 6 बजे डेंटिस्ट के पास जाना है।"),
        ("जिम जाना है", "जैसे बोलूंगा कि जिम जाना है। अरे सच में, जिम जाना है।"),
        ("मैं बता दूंगा", "जैसे ही वो बोलेगा मैं बता दूंगा।"),
        ("I'll send it", "I told him I'll send it."),
        ("I'll call her", "I'd like to say I'll call her."),
        ("I'll ask Ravi", "Say you asked him already and I'll ask Ravi."),
    ],
)
def test_a_real_plan_is_never_taken_for_an_example(quote: str, transcript: str) -> None:
    assert not is_example(quote, transcript)


def _item(title: str, raw: str | None = None, clock: dt.time | None = None) -> AnalysisItem:
    return AnalysisItem(
        title=title, act=SpeechAct.COMMITMENT, owner="self", source_quote=title,
        due=DueDate(raw=raw, time=clock),
    )


def test_an_alarm_for_lunch_and_the_lunch_are_one_item() -> None:
    kept, folded = fold_alarms(
        [_item("Set alarm for lunch", "1:25", dt.time(13, 25)), _item("Go to lunch"), _item("Set alarm")]
    )
    assert [(i.title, i.due.time) for i in kept] == [("Go to lunch", dt.time(13, 25))]
    assert len(folded) == 2


def test_different_things_and_bare_wake_ups_are_kept() -> None:
    items = [
        _item("Set alarm for lunch", "1", dt.time(13)),
        _item("Call Ravi"),
        _item("Lunch with Ravi"),
        _item("Set alarm", "5 am", dt.time(5)),
    ]
    assert fold_alarms(items) == (items, [])


# --- a summary interrupted by a restart ---------------------------------


async def _stranded(client, container, wav_bytes) -> str:
    """A finished recording put back to the middle of its summary."""
    session_id = await record_and_close(client, container, wav_bytes)
    session = await container.sessions_repo.get(session_id)
    session.status = SessionStatus.ANALYZING
    session.updated_at -= RESCUE_AFTER * 2
    await container.sessions_repo.put(session)
    return session_id


async def test_a_restart_in_the_middle_of_a_summary_finishes_it(client, container, wav_bytes) -> None:
    session_id = await _stranded(client, container, wav_bytes)
    job = next(
        j for j in await container.jobs_repo.list()
        if j.session_id == session_id and j.type is JobType.ANALYZE_SESSION
    )
    job.status = JobStatus.RUNNING
    await container.jobs_repo.put(job)

    await container.pipeline.requeue_unfinished()
    await container.pipeline.drain()
    assert (await container.sessions_repo.get(session_id)).status is SessionStatus.READY


async def test_a_session_no_job_is_working_on_is_picked_up(client, container, wav_bytes) -> None:
    session_id = await _stranded(client, container, wav_bytes)
    assert await container.pipeline.rescue_stranded() == 1
    await container.pipeline.drain()
    assert (await container.sessions_repo.get(session_id)).status is SessionStatus.READY
    assert await container.pipeline.rescue_stranded() == 0


async def test_a_summary_under_way_is_left_alone(client, container, wav_bytes) -> None:
    session_id = await _stranded(client, container, wav_bytes)
    session = await container.sessions_repo.get(session_id)
    session.updated_at = dt.datetime.now(dt.UTC)
    await container.sessions_repo.put(session)
    assert await container.pipeline.rescue_stranded() == 0
