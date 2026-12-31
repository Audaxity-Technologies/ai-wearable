"""P4: advice from the person's own precedents, and the rules that hold it there."""

from __future__ import annotations

import datetime as dt
import json

import pytest
from httpx import AsyncClient

from app.models.ask import AskMode, RetrievalResult, RetrievedItem, SourceKind
from app.services.ask import NO_MATCH_ANSWER, NO_PRECEDENT_ANSWER, AskService, quotes_in
from app.services.intent import is_advice, resolve
from app.services.llm.ask_prompts import ADVISE_SYSTEM_PROMPT, ASK_SYSTEM_PROMPT
from app.services.llm.fake_driver import FakeLLMDriver

LESSON = "Kabir: Lesson for me: never pay an agency a hundred percent upfront. Milestones only."

EXPERIENCE = RetrievedItem(
    label=1, kind=SourceKind.EXPERIENCE, id="x-1", session_id="c05",
    title="Paid FrameWorks the full amount upfront",
    content="Decision: Paid FrameWorks upfront. Outcome: two weeks late. "
            f"Lesson (their words): {LESSON}",
    quotes=[LESSON, "Pulkit: FrameWorks delivered two weeks late."],
    occurred_at=dt.datetime(2026, 2, 2, tzinfo=dt.UTC),
)
CONVERSATION = RetrievedItem(
    label=2, kind=SourceKind.CONVERSATION, id="c32", session_id="c32",
    title="Launch video", content="Shot the video in-house.",
    quotes=["Kabir: And it cost us basically nothing."],
)


class StubRetrieval:
    def __init__(self, *items: RetrievedItem) -> None:
        self.items = list(items)

    async def retrieve(self, question, *, user_id=None, limit=8, **_):
        return RetrievalResult(query=question, items=[i.model_copy() for i in self.items])


def advice(answer: str, sources: list[int], *, no_precedent=False, confident=True) -> str:
    return json.dumps({"answer": answer, "sources": sources,
                       "confident": confident, "no_precedent": no_precedent})


def service(llm: FakeLLMDriver, *items: RetrievedItem) -> AskService:
    return AskService(retrieval=StubRetrieval(*items), driver=llm)  # type: ignore[arg-type]


# --- telling advice from questions -------------------------------------------


@pytest.mark.parametrize("question", [
    "Should I pay the design agency their whole fee upfront?",
    "Should we outsource the next marketing video?",
    "Is it too early to pitch investors?",
    "Is it worth hiring a lawyer for this?",
    "Do you think I should take the offer?",
    "What would you do in my place?",
    "kya mujhe agency ko pura paisa advance mein de dena chahiye?",
    "Agency ko advance dena sahi rahega?",
    "ab main kya karun, offer le lun?",
    "क्या मुझे यह नौकरी लेनी चाहिए?",
])
def test_advice_questions_are_recognised(question: str) -> None:
    assert is_advice(question)


@pytest.mark.parametrize("question", [
    "When is the launch?",
    "Who makes our enclosure?",
    "How much is the subscription per month?",
    "What did I say I should do about the supplier?",
    "Did we decide we should raise the price?",
    "Can I see what Pulkit said about the deck?",
    "What's my OTP habit?",
])
def test_fact_questions_are_not_advice(question: str) -> None:
    assert not is_advice(question)


def test_the_caller_can_force_a_mode() -> None:
    assert resolve(AskMode.ADVICE, "When is the launch?") is AskMode.ADVICE
    assert resolve(AskMode.ANSWER, "Should I?") is AskMode.ANSWER


# --- the advisor --------------------------------------------------------------


async def test_advice_rests_on_the_persons_precedent() -> None:
    llm = FakeLLMDriver(responses=[advice(
        f'Last time you paid FrameWorks upfront and it came two weeks late. You said "{LESSON[7:]}" So I\'d pay in milestones.',
        [1],
    )])
    result = await service(llm, EXPERIENCE, CONVERSATION).ask(
        "Should I pay the new agency upfront?"
    )
    assert result.mode == "advice"
    assert llm.calls[0][0] == ADVISE_SYSTEM_PROMPT
    assert result.confident and result.grounded and not result.no_precedent
    assert [s.kind for s in result.sources] == [SourceKind.EXPERIENCE]
    assert result.unverified_quotes == []


async def test_a_quote_the_person_never_said_is_reported() -> None:
    llm = FakeLLMDriver(responses=[advice(
        'You said "agencies are always a waste of money". Pay in milestones.', [1],
    )])
    result = await service(llm, EXPERIENCE).ask("Should I pay upfront?")
    assert result.unverified_quotes == ["agencies are always a waste of money"]
    assert not result.confident


async def test_a_quote_from_an_uncited_source_gets_that_source_cited() -> None:
    llm = FakeLLMDriver(responses=[advice(
        'The in-house video worked: "it cost us basically nothing". Try that.', [1],
    )])
    result = await service(llm, EXPERIENCE, CONVERSATION).ask("Should we outsource the video?")
    assert result.unverified_quotes == []
    assert {s.id for s in result.sources} == {"x-1", "c32"}


async def test_uncited_advice_is_not_given() -> None:
    """General advice with no citation is replaced: not this assistant's job."""
    llm = FakeLLMDriver(responses=[advice("Generally, pay 30% upfront.", [7])])
    result = await service(llm, EXPERIENCE).ask("Should I pay upfront?")
    assert result.answer == NO_PRECEDENT_ANSWER
    assert result.no_precedent and not result.confident
    assert result.dropped_citations == [7]


async def test_no_precedent_is_an_answer_not_a_failure() -> None:
    llm = FakeLLMDriver(responses=[advice(
        "I haven't seen you buy property before. The closest is renting the HSR office, which is not the same.",
        [2], no_precedent=True,
    )])
    result = await service(llm, EXPERIENCE, CONVERSATION).ask("Should I buy a flat?")
    assert result.no_precedent and not result.confident
    assert "haven't seen you" in result.answer


async def test_nothing_retrieved_means_no_model_call() -> None:
    llm = FakeLLMDriver(fail=True)
    result = await service(llm).ask("Should I learn the guitar?")
    assert result.answer == NO_PRECEDENT_ANSWER and result.no_precedent
    assert llm.calls == []


async def test_an_outage_is_not_passed_off_as_no_precedent() -> None:
    result = await service(FakeLLMDriver(fail=True), EXPERIENCE).ask("Should I pay upfront?")
    assert result.degraded and result.mode == "advice"
    assert not result.no_precedent
    assert result.sources  # what matched is still shown


async def test_fact_questions_still_take_the_answer_path() -> None:
    llm = FakeLLMDriver(responses=[json.dumps(
        {"answer": "Two weeks late.", "sources": [1], "confident": True})])
    result = await service(llm, EXPERIENCE).ask("When did FrameWorks deliver?")
    assert result.mode == "answer" and llm.calls[0][0] == ASK_SYSTEM_PROMPT
    empty = await service(FakeLLMDriver()).ask("When is the launch?")
    assert empty.answer == NO_MATCH_ANSWER and not empty.no_precedent


def test_quotes_are_paired_and_short_ones_ignored() -> None:
    text = 'You said “never again, not even friends” and "ok" then "milestones only".'
    assert quotes_in(text) == ["never again, not even friends", "milestones only"]


async def test_the_api_takes_a_mode(client: AsyncClient) -> None:
    response = await client.post(
        "/v1/ask", params={"user_id": "dev-user"},
        json={"question": "Should I learn the guitar?", "mode": "advice"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["mode"] == "advice" and body["no_precedent"] is True
