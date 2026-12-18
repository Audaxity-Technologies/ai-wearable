"""The owner correcting what the app concluded.

Detection can say two statements disagree. It cannot say which is true -
that is a question about the world, and only the person who was there can
answer it. Until these, the app could show a contradiction and offer nothing
but Delete, which throws away the losing version along with the record that
the fact ever changed.

The property under test throughout: a correction never destroys history.
"""

from __future__ import annotations

import pytest

from app.core.errors import ValidationError
from app.models.memory import Memory, MemoryKind
from app.repositories.json_repo import JsonRepository
from app.services.memory import MemoryService

USER = "u1"
KEY = "fact::ship the launch"


@pytest.fixture
def service(tmp_path) -> MemoryService:
    return MemoryService(
        memories=JsonRepository(tmp_path / "memories.json", Memory)
    )


async def _conflicting_pair(service: MemoryService) -> tuple[Memory, Memory]:
    """Two memories that contradict each other, as the pipeline leaves them."""
    first = Memory(
        user_id=USER, kind=MemoryKind.FACT, key=KEY,
        name="Launch", content="Launch is in April",
    )
    second = Memory(
        user_id=USER, kind=MemoryKind.FACT, key=KEY,
        name="Launch", content="Launch is in June",
    )
    first.conflicts_with = [second.id]
    second.conflicts_with = [first.id]
    await service._memories.put(first)
    await service._memories.put(second)
    return first, second


# --- resolving a contradiction -------------------------------------------


async def test_the_kept_version_is_the_one_still_believed(service) -> None:
    april, june = await _conflicting_pair(service)
    kept = await service.resolve_conflict(june.id)
    assert kept.is_current
    assert kept.correction == "kept"


async def test_the_rejected_version_is_closed_not_deleted(service) -> None:
    april, june = await _conflicting_pair(service)
    await service.resolve_conflict(june.id)

    # Still readable: "what did we think in February" must keep working.
    rejected = await service.get(april.id)
    assert not rejected.is_current
    assert rejected.correction == "rejected"
    assert rejected.superseded_by == june.id


async def test_the_conflict_stops_being_reported_on_both_rows(service) -> None:
    april, june = await _conflicting_pair(service)
    await service.resolve_conflict(june.id)
    assert not (await service.get(june.id)).has_conflict
    assert not (await service.get(april.id)).has_conflict


async def test_resolving_marks_it_as_a_human_decision(service) -> None:
    # The distinction that stops a later recording quietly re-opening it.
    april, june = await _conflicting_pair(service)
    kept = await service.resolve_conflict(june.id)
    assert kept.was_corrected
    assert kept.corrected_at is not None


async def test_an_already_closed_version_can_be_reinstated(service) -> None:
    # The pipeline guessed the newer statement won; the owner says the older
    # one was right after all.
    april, june = await _conflicting_pair(service)
    april.valid_to = june.heard_at
    april.superseded_by = june.id
    await service._memories.put(april)

    kept = await service.resolve_conflict(april.id)
    assert kept.is_current
    assert kept.superseded_by is None


async def test_history_still_shows_both_versions(service) -> None:
    await _conflicting_pair(service)
    _, june = await _conflicting_pair(service)
    await service.resolve_conflict(june.id)
    versions = await service.history(user_id=USER, key=KEY)
    assert len(versions) >= 2


# --- rewriting a fact ----------------------------------------------------


async def test_a_correction_is_a_new_version_not_an_edit(service) -> None:
    original = Memory(
        user_id=USER, kind=MemoryKind.FACT, key=KEY,
        name="Launch", content="Launch is in April",
    )
    await service._memories.put(original)

    corrected = await service.correct(original.id, content="Launch is in May")
    assert corrected.id != original.id
    assert corrected.content == "Launch is in May"
    assert corrected.is_current


async def test_the_original_wording_stays_readable(service) -> None:
    original = Memory(
        user_id=USER, kind=MemoryKind.FACT, key=KEY,
        name="Launch", content="Launch is in April",
    )
    await service._memories.put(original)
    corrected = await service.correct(original.id, content="Launch is in May")

    kept = await service.get(original.id)
    assert kept.content == "Launch is in April"
    assert not kept.is_current
    assert kept.superseded_by == corrected.id


async def test_a_correction_keeps_the_evidence_that_was_heard(service) -> None:
    # The quote is what the recording contained; the correction is what the
    # owner says it meant. Both have to survive, or the app can rewrite its
    # own past without a trace.
    original = Memory(
        user_id=USER, kind=MemoryKind.FACT, key=KEY,
        name="Launch", content="Launch is in April",
        source_quotes=["we're launching in April"],
        source_session_ids=["s1"],
    )
    await service._memories.put(original)

    corrected = await service.correct(original.id, content="Launch is in May")
    assert corrected.source_quotes == ["we're launching in April"]
    assert corrected.source_session_ids == ["s1"]
    assert corrected.correction == "edited"


async def test_the_name_can_be_corrected_too(service) -> None:
    original = Memory(
        user_id=USER, kind=MemoryKind.FACT, key=KEY,
        name="Lunch", content="Lunch is in April",
    )
    await service._memories.put(original)
    corrected = await service.correct(
        original.id, content="Launch is in April", name="Launch"
    )
    assert corrected.name == "Launch"


async def test_an_empty_correction_is_refused(service) -> None:
    original = Memory(
        user_id=USER, kind=MemoryKind.FACT, key=KEY,
        name="Launch", content="Launch is in April",
    )
    await service._memories.put(original)
    with pytest.raises(ValidationError):
        await service.correct(original.id, content="   ")


async def test_a_correction_shows_up_as_a_change(service) -> None:
    original = Memory(
        user_id=USER, kind=MemoryKind.FACT, key=KEY,
        name="Launch", content="Launch is in April",
    )
    await service._memories.put(original)
    await service.correct(original.id, content="Launch is in May")
    assert await service.change_count(user_id=USER, key=KEY) >= 1
