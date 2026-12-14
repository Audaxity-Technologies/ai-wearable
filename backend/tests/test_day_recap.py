"""What happened on a day, as opposed to how much of it was recorded.

`DaySummary` already answers "is this day worth opening" in seconds and
places. It cannot answer "what happened", which is the question people
actually ask about yesterday, and the one a morning notification has to be
able to answer to be worth sending.

The risks these cover:

- a recap that claims something the day screen does not show
- a recap that reports a floated suggestion as a commitment, which is how
  an assistant starts telling you that you agreed to things
- a recap that arrives every morning saying nothing happened
"""

from __future__ import annotations

import datetime as dt

import pytest

from app.container import Container
from app.models.analysis import (
    AnalysisItem,
    ConversationAnalysis,
    DueDate,
    SpeechAct,
)
from app.models.tasks import Task
from app.services.day import DayService

from tests.test_day_ring import (
    DAY,
    TZ,
    USER,
    at,
    seed_segment,
    seed_session,
)

pytestmark = pytest.mark.anyio


@pytest.fixture
def service(container: Container) -> DayService:
    return container.day_service


async def seed_analysis(
    container: Container,
    *,
    items: list[AnalysisItem],
    session_id: str = "s1",
) -> ConversationAnalysis:
    analysis = ConversationAnalysis(
        session_id=session_id,
        user_id=USER,
        title="A conversation",
        summary="Something was discussed",
        items=items,
    )
    await container.analyses_repo.put(analysis)
    return analysis


def item(
    title: str,
    act: SpeechAct,
    *,
    owner: str = "self",
    quote: str = "that is what was said",
) -> AnalysisItem:
    return AnalysisItem(title=title, act=act, owner=owner, source_quote=quote)


# --- the three kinds, kept apart ------------------------------------------


async def test_a_commitment_is_reported_as_one(
    container: Container, service: DayService
) -> None:
    await seed_session(container)
    await seed_segment(container, seq=0, start=at(9))
    await seed_analysis(
        container, items=[item("Send the deck", SpeechAct.COMMITMENT)]
    )

    recap = await service.recap(user_id=USER, tz=TZ, date=DAY)
    assert [m.title for m in recap.commitments] == ["Send the deck"]


async def test_a_decision_is_not_filed_as_a_commitment(
    container: Container, service: DayService
) -> None:
    await seed_session(container)
    await seed_segment(container, seq=0, start=at(9))
    await seed_analysis(
        container, items=[item("Going with option B", SpeechAct.DECISION)]
    )

    recap = await service.recap(user_id=USER, tz=TZ, date=DAY)
    assert [m.title for m in recap.decisions] == ["Going with option B"]
    assert recap.commitments == []


async def test_a_suggestion_is_reported_as_nothing(
    container: Container, service: DayService
) -> None:
    # "Maybe we should send it" is not something you agreed to. Promoting a
    # floated idea is how the app starts inventing your obligations.
    await seed_session(container)
    await seed_segment(container, seq=0, start=at(9))
    await seed_analysis(
        container, items=[item("Maybe send the deck", SpeechAct.SUGGESTION)]
    )

    recap = await service.recap(user_id=USER, tz=TZ, date=DAY)
    assert recap.commitments == []
    assert recap.decisions == []
    assert recap.asks == []


async def test_an_assignment_is_reported_as_an_ask(
    container: Container, service: DayService
) -> None:
    await seed_session(container)
    await seed_segment(container, seq=0, start=at(9))
    await seed_analysis(
        container,
        items=[item("Send the invoice", SpeechAct.ASSIGNMENT, owner="Pulkit")],
    )

    recap = await service.recap(user_id=USER, tz=TZ, date=DAY)
    assert [m.title for m in recap.asks] == ["Send the invoice"]


# --- provenance -----------------------------------------------------------


async def test_every_moment_carries_the_words_behind_it(
    container: Container, service: DayService
) -> None:
    await seed_session(container)
    await seed_segment(container, seq=0, start=at(9))
    await seed_analysis(
        container,
        items=[
            item(
                "Send the deck",
                SpeechAct.COMMITMENT,
                quote="I'll send the deck tonight",
            )
        ],
    )

    recap = await service.recap(user_id=USER, tz=TZ, date=DAY)
    assert recap.commitments[0].quote == "I'll send the deck tonight"


async def test_a_moment_points_back_at_its_conversation(
    container: Container, service: DayService
) -> None:
    await seed_session(container)
    await seed_segment(container, seq=0, start=at(9))
    await seed_analysis(
        container, items=[item("Send the deck", SpeechAct.COMMITMENT)]
    )

    recap = await service.recap(user_id=USER, tz=TZ, date=DAY)
    assert recap.commitments[0].session_id == "s1"


# --- agreeing with the day screen -----------------------------------------


async def test_another_days_conversation_is_not_included(
    container: Container, service: DayService
) -> None:
    # The recap is built from the same arcs the ring draws. A conversation
    # with no segments on this day has no arc, so it must not appear.
    await seed_session(container, session_id="s2")
    await seed_analysis(
        container,
        session_id="s2",
        items=[item("Yesterday's promise", SpeechAct.COMMITMENT)],
    )

    recap = await service.recap(user_id=USER, tz=TZ, date=DAY)
    assert recap.commitments == []


async def test_coverage_matches_the_ring(
    container: Container, service: DayService
) -> None:
    await seed_session(container)
    await seed_segment(container, seq=0, start=at(9), duration_s=120.0)

    ring = await service.ring(user_id=USER, tz=TZ, date=DAY)
    recap = await service.recap(user_id=USER, tz=TZ, date=DAY)
    assert recap.recorded_s == ring.recorded_s
    assert recap.conversations == ring.session_count


# --- having nothing to say ------------------------------------------------


async def test_an_empty_day_says_so_rather_than_failing(
    service: DayService,
) -> None:
    recap = await service.recap(user_id=USER, tz=TZ, date=DAY)
    assert recap.nothing_happened
    assert recap.conversations == 0


async def test_a_day_with_a_commitment_is_not_empty(
    container: Container, service: DayService
) -> None:
    await seed_session(container)
    await seed_segment(container, seq=0, start=at(9))
    await seed_analysis(
        container, items=[item("Send the deck", SpeechAct.COMMITMENT)]
    )

    recap = await service.recap(user_id=USER, tz=TZ, date=DAY)
    assert not recap.nothing_happened


# --- what is still open ---------------------------------------------------


async def test_a_task_opened_that_day_and_still_open_is_named(
    container: Container, service: DayService
) -> None:
    # Named, not counted: "3 still open" is not something anyone can act on.
    task = Task(
        user_id=USER,
        title="Send the deck",
        owner="self",
        act=SpeechAct.COMMITMENT,
        created_at=at(10),
        source_session_id="s1",
    )
    await container.tasks_repo.put(task)

    recap = await service.recap(user_id=USER, tz=TZ, date=DAY)
    assert "Send the deck" in recap.still_open
