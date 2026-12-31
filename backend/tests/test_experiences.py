"""P3: experiences, and the verification that stands between the model and them.

The model's answers here are scripted, so each test pins one rule: what the
model may claim, and what the code keeps of it.
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import pytest
from httpx import AsyncClient

from app.container import Container
from app.core.errors import LLMError
from app.models.analysis import ConversationAnalysis
from app.models.ask import SourceKind
from app.models.domain import Segment, Session, TranscriptSpan
from app.models.experiences import (
    ConsolidationState,
    Evidence,
    Experience,
    ExperienceStatus,
)
from app.models.memory import Memory, MemoryBasis
from app.models.tasks import Task
from app.models.utterances import Utterance
from app.repositories.json_repo import JsonRepository
from app.services import experiences as experiences_module
from app.services.embeddings.fake_driver import FakeEmbedder
from app.services.embeddings.index import VectorIndex
from app.repositories.blob import LocalBlobStore
from app.services.experiences import ExperienceService, numbers_check
from app.services.llm.fake_driver import FakeLLMDriver
from app.services.retrieval import RetrievalService
from app.services.utterances import UtteranceService

USER = "u-1"
T0 = dt.datetime(2026, 2, 2, 11, tzinfo=dt.UTC)

#: Two conversations: a decision, and weeks later what came of it.
CONVERSATIONS = {
    "c1": ("FrameWorks agency call", T0, [
        "Tanmay: Our quote is one point two lakh, delivery in three weeks.",
        "Kabir: Okay, I'll pay FrameWorks the full amount upfront today.",
    ]),
    "c2": ("Retro on the FrameWorks film", T0 + dt.timedelta(days=49), [
        "Pulkit: FrameWorks delivered two weeks late and the total came to one point six lakh.",
        "Kabir: Lesson for me: never pay an agency a hundred percent upfront. Milestones only.",
    ]),
}


def _respond(*passes: dict) -> FakeLLMDriver:
    return FakeLLMDriver(responses=[json.dumps(p) for p in passes])


@pytest.fixture
async def world(tmp_path: Path) -> dict:
    repos = {
        "sessions": JsonRepository(tmp_path / "s.json", Session),
        "analyses": JsonRepository(tmp_path / "a.json", ConversationAnalysis),
        "utterances": JsonRepository(tmp_path / "u.json", Utterance),
        "experiences": JsonRepository(tmp_path / "x.json", Experience),
        "state": JsonRepository(tmp_path / "st.json", ConsolidationState),
    }
    index = UtteranceService(utterances=repos["utterances"])
    for sid, (title, at, lines) in CONVERSATIONS.items():
        session = Session(id=sid, user_id=USER, tz="UTC", started_at=at,
                          transcript="\n".join(lines))
        await repos["sessions"].put(session)
        await repos["analyses"].put(ConversationAnalysis(id=sid, session_id=sid, title=title))
        await index.rebuild_for_session(session, [Segment(
            id=f"g-{sid}", session_id=sid, user_id=USER, seq=0, started_at=at,
            duration_s=20, mime_type="audio/m4a", size_bytes=1, blob_key=f"b-{sid}",
            spans=[TranscriptSpan(start_s=i * 10.0, end_s=i * 10.0 + 8, text=t)
                   for i, t in enumerate(lines)],
        )])
    repos["retrieval"] = RetrievalService(
        sessions=repos["sessions"], analyses=repos["analyses"],
        memories=JsonRepository(tmp_path / "m.json", Memory),
        tasks=JsonRepository(tmp_path / "t.json", Task),
        utterances=repos["utterances"],
        vectors=VectorIndex(embedder=FakeEmbedder(), store=LocalBlobStore(tmp_path / "v")),
        experiences=repos["experiences"],
    )
    return repos


def _service(world: dict, llm: FakeLLMDriver) -> ExperienceService:
    return ExperienceService(
        experiences=world["experiences"], state=world["state"],
        sessions=world["sessions"], analyses=world["analyses"],
        utterances=world["utterances"], llm=llm, retrieval=world["retrieval"],
    )


#: Pass 1 sees c1 alone (L1, L2). Pass 2 sees c1 as EARLIER (L1, L2) and c2
#: as NEW (L3, L4), with the pass-1 record shown as x1.
DECISION = {"experiences": [{
    "situation": "Launch film for demo day",
    "decision": "Paid FrameWorks the full amount upfront",
    "decision_lines": ["L2"],
}]}
OUTCOME = {"experiences": [{
    "existing": "x1",
    "outcome": "Delivered two weeks late",
    "outcome_lines": ["L3"],
    "lesson": "Pay agencies in milestones",
    "lesson_said": True,
    "lesson_lines": ["L4"],
}]}


async def test_an_outcome_weeks_later_completes_its_decision(world: dict) -> None:
    llm = _respond(DECISION, OUTCOME)
    service = _service(world, llm)
    report = await service.consolidate(USER)
    assert (report.conversations_read, report.created, report.updated) == (2, 1, 1)

    # The second pass was shown the decision's conversation, found by
    # retrieval, before the new one - and the record it could update.
    prompt = llm.calls[1][1]
    assert prompt.index("EARLIER") < prompt.index("NEW")
    assert "L2: Kabir: Okay, I'll pay FrameWorks" in prompt
    assert "L3: Pulkit: FrameWorks delivered" in prompt
    assert "x1: decision: Paid FrameWorks the full amount upfront" in prompt

    [row] = await service.list(USER)
    assert row.status is ExperienceStatus.RESOLVED
    assert row.basis is MemoryBasis.PROPOSED
    assert row.source_session_ids == ["c1", "c2"]
    # The lesson is the person's line, copied from the index - not the
    # model's paraphrase of it.
    assert row.lesson_said
    assert row.lesson == CONVERSATIONS["c2"][2][1]
    assert row.lesson_evidence[0].utterance_id
    assert row.outcome_evidence[0].text == CONVERSATIONS["c2"][2][0]


async def test_a_figure_not_in_the_cited_lines_never_survives(world: dict) -> None:
    """The measured failure: 'seven ninety nine' written as 'Rs 7.99'."""
    wrong = {"experiences": [{
        "decision": "Paid FrameWorks Rs 1.2 upfront",
        "decision_lines": ["L2"],
    }]}
    service = _service(world, _respond(wrong, {"experiences": []}))
    report = await service.consolidate(USER)
    [row] = await service.list(USER)
    assert "1.2" not in row.decision
    assert CONVERSATIONS["c1"][2][1] in row.decision  # the line itself instead
    assert report.numbers_corrected == 1
    assert any("figure" in flag for flag in row.flags)


def test_numbers_check_reads_figures_not_words() -> None:
    line = [Evidence(session_id="s", utterance_id="u", text="Rent is 45,000 a month.",
                     said_at=T0)]
    assert numbers_check("Rent of 45000", line)
    assert not numbers_check("Rent of 4500", line)
    assert numbers_check("No figures at all", line)


async def test_a_line_that_was_never_shown_cites_nothing(world: dict) -> None:
    invented = {"experiences": [{"decision": "Something", "decision_lines": ["L99"]}]}
    service = _service(world, _respond(invented, {"experiences": []}))
    report = await service.consolidate(USER)
    assert await service.list(USER) == []
    assert report.rejected == {"no decision line": 1}


async def test_an_outcome_cannot_precede_its_decision(world: dict) -> None:
    # Pass 2 claims c1's line L1 (said before the decision line was) as the
    # outcome of a decision made in c2.
    backwards = {"experiences": [{
        "decision": "Never pay upfront again", "decision_lines": ["L4"],
        "outcome": "Quoted three weeks", "outcome_lines": ["L1"],
    }]}
    service = _service(world, _respond({"experiences": []}, backwards))
    report = await service.consolidate(USER)
    [row] = await service.list(USER)
    assert row.outcome_evidence == [] and row.status is ExperienceStatus.OPEN
    assert report.rejected == {"outcome before decision": 1}


async def test_a_said_lesson_must_cite_where_it_was_said(world: dict) -> None:
    unsupported = {"experiences": [{
        "decision": "Paid upfront", "decision_lines": ["L2"],
        "lesson": "Never again", "lesson_said": True, "lesson_lines": [],
    }]}
    service = _service(world, _respond(unsupported, {"experiences": []}))
    report = await service.consolidate(USER)
    [row] = await service.list(USER)
    assert row.lesson == "" and not row.lesson_said
    assert report.rejected == {"said lesson without its line": 1}


async def test_an_inferred_lesson_needs_an_outcome(world: dict) -> None:
    premature = {"experiences": [{
        "decision": "Paid upfront", "decision_lines": ["L2"],
        "lesson": "Upfront payment is risky", "lesson_said": False,
    }]}
    service = _service(world, _respond(premature, {"experiences": []}))
    report = await service.consolidate(USER)
    [row] = await service.list(USER)
    assert row.lesson == ""
    assert report.rejected == {"inferred lesson without an outcome": 1}


async def test_the_same_decision_twice_is_one_experience(world: dict) -> None:
    again = {"experiences": [{"decision": "Paid upfront", "decision_lines": ["L2"]}]}
    service = _service(world, _respond(DECISION, again))
    report = await service.consolidate(USER)
    assert len(await service.list(USER)) == 1
    assert (report.created, report.updated) == (1, 1)


async def test_a_rate_limit_waits_then_stops_without_skipping_ahead(
    world: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(experiences_module, "RETRY_WAITS", (0.0, 0.0))
    limited = FakeLLMDriver(fail=True, retryable=True)
    service = _service(world, limited)
    report = await service.consolidate(USER)
    assert report.conversations_read == 0
    assert len(limited.calls) == 3  # the call, then one retry per wait
    assert "stopped" in report.errors[0]

    # Next night, with the provider back: it starts at the first unread one.
    service = _service(world, _respond(DECISION, OUTCOME))
    report = await service.consolidate(USER)
    assert report.conversations_read == 2
    assert (await service.list(USER))[0].status is ExperienceStatus.RESOLVED


async def test_an_unusable_answer_costs_one_conversation_not_the_night(
    world: dict,
) -> None:
    service = _service(world, FakeLLMDriver(responses=["not json at all", json.dumps(DECISION)]))
    report = await service.consolidate(USER)
    assert report.conversations_read == 2
    assert len(report.errors) == 1


async def test_rejections_are_shown_to_the_next_pass(world: dict) -> None:
    llm = _respond(DECISION, {"experiences": []})
    service = _service(world, llm)
    await service.consolidate(USER, limit=1)
    [row] = await service.list(USER)
    await service.reject(row.id, user_id=USER, reason="I didn't decide that")
    assert await service.list(USER) == []

    await service.consolidate(USER)
    last_prompt = llm.calls[-1][1]
    assert "REJECTED BY THE PERSON" in last_prompt
    assert "I didn't decide that" in last_prompt


async def test_retrieval_answers_with_the_persons_own_lesson(world: dict) -> None:
    service = _service(world, _respond(DECISION, OUTCOME))
    await service.consolidate(USER)
    result = await world["retrieval"].retrieve(
        "paid FrameWorks the full amount upfront, delivered late", user_id=USER
    )
    experience = next(i for i in result.items if i.kind is SourceKind.EXPERIENCE)
    assert experience.quotes[0] == CONVERSATIONS["c2"][2][1]  # lesson first
    assert "Lesson (their words)" in experience.content

    [row] = await service.list(USER)
    await service.reject(row.id, user_id=USER)
    result = await world["retrieval"].retrieve(
        "paid FrameWorks the full amount upfront, delivered late", user_id=USER
    )
    assert all(i.kind is not SourceKind.EXPERIENCE for i in result.items)


async def test_deleting_a_conversation_takes_its_lines_out(world: dict) -> None:
    service = _service(world, _respond(DECISION, OUTCOME))
    await service.consolidate(USER)

    assert await service.forget_session("c2") == 0
    [row] = await service.list(USER)
    assert row.status is ExperienceStatus.OPEN and row.outcome == ""
    assert row.lesson == "" and "c2" not in row.source_session_ids

    assert await service.forget_session("c1") == 1  # its decision was there
    assert await service.list(USER, include_retired=True) == []


# --- API ---------------------------------------------------------------------


async def test_the_api_lists_confirms_and_rejects(
    client: AsyncClient, container: Container
) -> None:
    row = await container.experiences_repo.put(Experience(
        user_id="dev-user", decision="Paid upfront",
        decision_evidence=[Evidence(session_id="s", utterance_id="u",
                                    text="I'll pay upfront.", said_at=T0)],
    ))
    params = {"user_id": "dev-user"}
    body = (await client.get("/v1/experiences", params=params)).json()
    assert body["total"] == 1

    confirmed = (await client.post(f"/v1/experiences/{row.id}/confirm", params=params)).json()
    assert confirmed["basis"] == "decided"

    rejected = await client.post(
        f"/v1/experiences/{row.id}/reject", params=params, json={"reason": "wrong"}
    )
    assert rejected.json()["retired_reason"] == "wrong"
    assert (await client.get("/v1/experiences", params=params)).json()["total"] == 0

    missing = await client.post("/v1/experiences/nope/confirm", params=params)
    assert missing.status_code == 404


async def test_another_users_experience_is_not_found(
    client: AsyncClient, container: Container
) -> None:
    row = await container.experiences_repo.put(Experience(user_id="someone-else", decision="x"))
    response = await client.post(
        f"/v1/experiences/{row.id}/confirm", params={"user_id": "dev-user"}
    )
    assert response.status_code == 404


async def test_consolidate_now_reports_what_it_read(client: AsyncClient) -> None:
    response = await client.post("/v1/experiences/consolidate", params={"user_id": "dev-user"})
    assert response.status_code == 200
    assert response.json()["conversations_read"] == 0


def test_llm_errors_are_retryable_by_default() -> None:
    assert LLMError("x").retryable


async def test_the_decision_an_outcome_belongs_to_is_never_crowded_out(
    world: dict,
) -> None:
    """Measured on the bench: newest-first open records pushed the old
    decision out of the window, and its outcome started a duplicate."""
    llm = _respond(DECISION, OUTCOME)
    service = _service(world, llm)
    await service.consolidate(USER, limit=1)
    for n in range(20):
        await world["experiences"].put(Experience(
            user_id=USER, decision=f"Unrelated errand {n}",
            decision_evidence=[Evidence(session_id="elsewhere", utterance_id=f"e{n}",
                                        text="errand", said_at=T0 + dt.timedelta(days=30))],
        ))
    await service.consolidate(USER)
    assert "x1: decision: Paid FrameWorks the full amount upfront" in llm.calls[-1][1]
    [row] = [r for r in await service.list(USER) if "FrameWorks" in r.decision]
    assert row.status is ExperienceStatus.RESOLVED


async def test_a_shared_word_does_not_admit_an_experience(world: dict) -> None:
    """Measured: "where do we work from?" admitted "two days off work for
    the surgery" on the word "work". Experiences are advice: they must be
    about the question. FakeEmbedder is a bag of words, so a single shared
    word among many stays below the floor."""
    await world["experiences"].put(Experience(
        user_id=USER,
        decision="Take two days off work and travel home for the surgery",
        decision_evidence=[Evidence(session_id="c1", utterance_id="z",
                                    text="I'll take two days off work for Papa's surgery.",
                                    said_at=T0)],
    ))
    result = await world["retrieval"].retrieve("Where do we work from?", user_id=USER)
    assert all(i.kind is not SourceKind.EXPERIENCE for i in result.items)

    result = await world["retrieval"].retrieve(
        "Should I take days off work for the surgery?", user_id=USER
    )
    assert any(i.kind is SourceKind.EXPERIENCE for i in result.items)
