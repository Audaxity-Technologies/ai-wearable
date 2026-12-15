"""Rejections: the owner's deletions, fed back to extraction.

Deleting a memory used to be suppression and nothing else. These tests pin the
two halves of the change — that the judgement is kept, and that what reaches a
prompt stays bounded — plus the one thing a feature like this most easily gets
wrong: changing the prompt for users who have rejected nothing.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from app.core.time_utils import utc_now
from app.models.domain import Session
from app.models.memory import Memory, MemoryKind, Rejection
from app.repositories.json_repo import JsonRepository
from app.services.analysis import AnalysisService
from app.services.llm.fake_driver import FakeLLMDriver
from app.services.memory import MemoryService
from app.services.rejections import (
    CACHE_TTL_SECONDS,
    MAX_AGE_DAYS,
    MAX_EXAMPLE_CHARS,
    MAX_EXAMPLES,
    MAX_TOTAL_CHARS,
    RejectionService,
)


@pytest.fixture
def rejections(tmp_path) -> RejectionService:
    return RejectionService(
        rejections=JsonRepository(tmp_path / "rejections.json", Rejection)
    )


@pytest.fixture
def memories(tmp_path) -> JsonRepository[Memory]:
    return JsonRepository(tmp_path / "memories.json", Memory)


@pytest.fixture
def service(memories, rejections: RejectionService) -> MemoryService:
    return MemoryService(memories=memories, rejections=rejections)


def make_memory(
    content: str = "The launch moved to June",
    *,
    name: str = "launch date",
    user_id: str = "manan",
) -> Memory:
    return Memory(
        user_id=user_id,
        kind=MemoryKind.FACT,
        key=f"fact:{name}",
        name=name,
        content=content,
        source_session_ids=["session-1"],
        source_quotes=["we moved the launch to June"],
    )


# --- the judgement is kept -------------------------------------------------


async def test_deleting_a_memory_records_what_it_said(
    service: MemoryService, memories, rejections: RejectionService
) -> None:
    memory = make_memory()
    await memories.put(memory)

    await service.delete(memory.id)

    recorded = await rejections.list_for("manan")
    assert [row.content for row in recorded] == ["The launch moved to June"]
    assert recorded[0].memory_id == memory.id
    assert await memories.get(memory.id) is None


async def test_a_private_deletion_leaves_no_record(
    service: MemoryService, memories, rejections: RejectionService
) -> None:
    """Keeping a rejection would preserve exactly what was asked to be gone."""
    memory = make_memory("Her diagnosis came back positive")
    await memories.put(memory)

    await service.delete(memory.id, remember_as_example=False)

    assert await rejections.list_for("manan") == []
    assert await memories.get(memory.id) is None


async def test_memory_works_without_the_rejection_service(memories) -> None:
    """Optional dependency: deletion is then suppression, as it always was."""
    bare = MemoryService(memories=memories)
    memory = make_memory()
    await memories.put(memory)

    await bare.delete(memory.id)

    assert await memories.get(memory.id) is None


async def test_purging_a_session_is_not_a_rejection(
    service: MemoryService, memories, rejections: RejectionService
) -> None:
    """The user removed a recording, not a reading of it.

    The fact may have been perfectly correct and simply has no evidence left.
    Teaching extraction to avoid it would be learning from a deletion nobody
    meant as a correction.
    """
    memory = make_memory()
    await memories.put(memory)

    assert await service.delete_for_session("session-1") == 1

    assert await memories.get(memory.id) is None
    assert await rejections.list_for("manan") == []


# --- what reaches a prompt stays bounded -----------------------------------


async def test_only_the_newest_handful_is_shown(
    rejections: RejectionService,
) -> None:
    for index in range(MAX_EXAMPLES + 5):
        await rejections.record(make_memory(f"Wrong fact number {index}"))

    examples = await rejections.examples("manan")
    assert len(examples) == MAX_EXAMPLES
    assert "Wrong fact number 12" in examples[0]  # newest first


async def test_old_rejections_age_out(
    rejections: RejectionService, tmp_path
) -> None:
    """A mistake we stopped making should stop being mentioned."""
    stale = Rejection(
        user_id="manan",
        content="Something corrected long ago",
        created_at=utc_now() - timedelta(days=MAX_AGE_DAYS + 1),
    )
    await rejections._rejections.put(stale)
    await rejections.record(make_memory("Something corrected yesterday"))

    examples = await rejections.examples("manan")
    assert examples == ["launch date: Something corrected yesterday"]


async def test_the_worst_case_fits_inside_the_total_budget(
    rejections: RejectionService,
) -> None:
    """At the current caps the count binds first; the total is the backstop.

    Eight examples of 180 characters is 1,440, inside the 1,600 budget. The
    total is kept anyway, because it is the bound that survives someone
    raising `MAX_EXAMPLES` without thinking about cost.
    """
    long_text = "x" * (MAX_EXAMPLE_CHARS * 2)
    for _ in range(MAX_EXAMPLES + 3):
        await rejections.record(make_memory(long_text, name="x"))

    examples = await rejections.examples("manan")
    assert len(examples) == MAX_EXAMPLES
    assert all(len(example) <= MAX_EXAMPLE_CHARS for example in examples)
    assert sum(len(example) for example in examples) <= MAX_TOTAL_CHARS


async def test_the_budget_stops_rather_than_truncating(
    rejections: RejectionService, monkeypatch
) -> None:
    """Half a rejected fact is a statement nobody made."""
    monkeypatch.setattr(
        "app.services.rejections.MAX_TOTAL_CHARS", MAX_EXAMPLE_CHARS * 2 + 50
    )
    for index in range(5):
        await rejections.record(
            make_memory("x" * MAX_EXAMPLE_CHARS, name=f"x{index}")
        )

    examples = await rejections.examples("manan")
    assert len(examples) == 2
    assert all(len(example) == MAX_EXAMPLE_CHARS for example in examples)


async def test_one_rejection_is_capped_on_its_own(
    rejections: RejectionService,
) -> None:
    await rejections.record(make_memory("y" * 1000, name="y"))
    assert len(((await rejections.examples("manan"))[0])) == MAX_EXAMPLE_CHARS


async def test_the_name_is_added_only_when_it_says_something_new(
    rejections: RejectionService,
) -> None:
    await rejections.record(
        make_memory("Manav is a project, not a person", name="Manav")
    )
    await rejections.record(make_memory("Based in Pune", name="location"))

    examples = await rejections.examples("manan")
    assert "Based in Pune" in examples[0]
    assert examples[0].startswith("location: ")
    assert examples[1] == "Manav is a project, not a person"  # name is in it


async def test_rejections_are_per_user(rejections: RejectionService) -> None:
    await rejections.record(make_memory("Mine", user_id="manan"))
    await rejections.record(make_memory("Theirs", user_id="someone-else"))

    assert len(await rejections.examples("manan")) == 1
    assert "Mine" in (await rejections.examples("manan"))[0]


# --- the cache -------------------------------------------------------------


async def test_a_new_rejection_is_visible_to_the_next_analysis(
    rejections: RejectionService,
) -> None:
    """Not the one after it: the cache is cleared on every write."""
    await rejections.record(make_memory("First"))
    assert len(await rejections.examples("manan")) == 1

    await rejections.record(make_memory("Second"))
    assert len(await rejections.examples("manan")) == 2


async def test_any_memory_mutation_clears_the_cache(
    service: MemoryService, memories, rejections: RejectionService
) -> None:
    first = make_memory("First fact")
    second = make_memory("Second fact", name="second")
    await memories.put(first)
    await memories.put(second)

    await service.delete(first.id)
    assert len(await rejections.examples("manan")) == 1

    await service.delete(second.id)
    assert len(await rejections.examples("manan")) == 2


async def test_the_cache_is_served_while_it_is_warm(
    rejections: RejectionService,
) -> None:
    await rejections.record(make_memory("First"))
    await rejections.examples("manan")

    # Written behind the service's back: only a cache hit explains the miss.
    await rejections._rejections.put(
        Rejection(user_id="manan", content="Written directly")
    )
    assert len(await rejections.examples("manan")) == 1

    rejections.invalidate("manan")
    assert len(await rejections.examples("manan")) == 2


async def test_a_stale_cache_entry_is_refetched(
    rejections: RejectionService,
) -> None:
    await rejections.record(make_memory("First"))
    await rejections.examples("manan")

    stored_at, selected = rejections._cache["manan"]
    rejections._cache["manan"] = (
        stored_at - timedelta(seconds=CACHE_TTL_SECONDS + 1),
        selected,
    )
    await rejections._rejections.put(
        Rejection(user_id="manan", content="Arrived later")
    )

    assert len(await rejections.examples("manan")) == 2


async def test_active_ids_are_the_ones_in_the_prompt(
    rejections: RejectionService,
) -> None:
    kept = [
        await rejections.record(make_memory(f"Fact {index}"))
        for index in range(MAX_EXAMPLES + 2)
    ]
    active = await rejections.active_ids("manan")

    assert len(active) == MAX_EXAMPLES
    assert kept[-1].id in active  # newest
    assert kept[0].id not in active  # oldest, aged past the count


# --- the prompt ------------------------------------------------------------


def make_analysis_session(user_id: str = "manan") -> Session:
    return Session(
        user_id=user_id,
        tz="Asia/Kolkata",
        started_at=datetime(2026, 11, 19, 11, 30, tzinfo=UTC),
        transcript=(
            "I'll send the compliance forms by Friday. "
            "We should probably also redo the deck."
        ),
    )


async def test_the_prompt_is_unchanged_for_a_user_with_no_rejections(
    rejections: RejectionService,
) -> None:
    """The regression this is most likely to cause, pinned.

    A prompt that quietly differs between users with and without history is a
    prompt whose regressions cannot be reproduced.
    """
    session = make_analysis_session()
    driver = FakeLLMDriver()
    without = AnalysisService(driver=driver)
    with_service = AnalysisService(driver=driver, rejections=rejections)

    await without.analyze(session)
    bare_prompt = driver.calls[-1][1]
    await with_service.analyze(session)
    assert driver.calls[-1][1] == bare_prompt


async def test_rejections_reach_the_user_message_not_the_system_prompt(
    rejections: RejectionService,
) -> None:
    """The system prompt is cacheable only while it is identical for everyone."""
    await rejections.record(make_memory("We should probably redo the deck"))
    driver = FakeLLMDriver()
    service = AnalysisService(driver=driver, rejections=rejections)

    await service.analyze(make_analysis_session())

    system, user = driver.calls[-1]
    assert "PREVIOUSLY REJECTED" in user
    assert "We should probably redo the deck" in user
    assert "PREVIOUSLY REJECTED" not in system


async def test_the_block_comes_after_the_transcript(
    rejections: RejectionService,
) -> None:
    """The rules the model reads first are the written ones."""
    await rejections.record(make_memory("A rejected fact"))
    driver = FakeLLMDriver()
    service = AnalysisService(driver=driver, rejections=rejections)

    await service.analyze(make_analysis_session())

    prompt = driver.calls[-1][1]
    assert prompt.index("compliance forms") < prompt.index("PREVIOUSLY REJECTED")


async def test_another_users_rejections_never_appear(
    rejections: RejectionService,
) -> None:
    await rejections.record(make_memory("Not yours", user_id="someone-else"))
    driver = FakeLLMDriver()
    service = AnalysisService(driver=driver, rejections=rejections)

    await service.analyze(make_analysis_session(user_id="manan"))

    assert "Not yours" not in driver.calls[-1][1]
