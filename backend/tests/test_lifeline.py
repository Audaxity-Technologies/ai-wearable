"""The Lifeline: a day as a line with a branch per conversation.

Built on the same arcs as the ring, so these check only what is new: one
branch per conversation, its nodes, the gaps between, and the life span.
"""

from __future__ import annotations

import datetime as dt

import pytest

from app.container import Container
from app.models.analysis import SpeechAct
from app.models.status import SessionStatus
from app.services.day import DayService

from tests.test_day_recap import item, seed_analysis
from tests.test_day_ring import DAY, TZ, USER, at, seed_segment, seed_session

pytestmark = pytest.mark.anyio


@pytest.fixture
def service(container: Container) -> DayService:
    return container.day_service


async def _closed(container: Container, sid: str) -> None:
    session = await container.sessions_repo.get(sid)
    session.status = SessionStatus.READY
    await container.sessions_repo.put(session)


async def test_one_branch_per_conversation_with_its_nodes(
    container: Container, service: DayService
) -> None:
    await seed_session(container, session_id="s1")
    await seed_segment(container, seq=0, start=at(9), session_id="s1")
    await seed_segment(container, seq=1, start=at(9, 1), session_id="s1")
    await seed_session(container, session_id="s2")
    await seed_segment(container, seq=0, start=at(14), session_id="s2")
    for sid in ("s1", "s2"):
        await _closed(container, sid)
    await seed_analysis(
        container,
        session_id="s1",
        items=[
            item("Send the deck", SpeechAct.COMMITMENT),
            item("Maybe lunch", SpeechAct.SUGGESTION),
        ],
    )

    day = await service.lifeline(user_id=USER, tz=TZ, date=DAY, now=at(9) + dt.timedelta(days=1))

    assert [b.session_id for b in day.branches] == ["s1", "s2"]
    assert [i.title for i in day.branches[0].items] == ["Send the deck"]
    assert day.promises == 1
    assert day.talks == 2
    # Nine to two with nothing recorded is drawn, not hidden.
    assert len(day.gaps) == 1
    assert not day.is_today


async def test_an_open_session_today_is_a_live_branch(
    container: Container, service: DayService
) -> None:
    await seed_session(container, session_id="s1")  # still open, no audio yet

    day = await service.lifeline(user_id=USER, tz=TZ, now=at(9, 5))

    assert day.is_today
    assert [b.live for b in day.branches] == [True]
    assert day.branches[0].end == at(9, 5)


async def test_life_covers_every_day_since_the_first(
    container: Container, service: DayService
) -> None:
    await seed_session(container, session_id="s1")
    await seed_analysis(
        container, session_id="s1", items=[item("Send it", SpeechAct.COMMITMENT)]
    )

    life = await service.life(
        user_id=USER, tz=TZ, now=at(9) + dt.timedelta(days=3)
    )

    assert life.first == DAY
    assert [d.date for d in life.days][-1] == DAY + dt.timedelta(days=3)
    assert len(life.days) == 4
    assert life.days[0].talks == 1 and life.days[0].promises == 1
    assert life.days[1].talks == 0
