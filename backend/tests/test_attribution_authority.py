"""Manual assignment is authority, and how each label was earned is counted.

See docs/OMI_ADOPTION_PLAN.md §D6.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from app.models.analysis import (
    OWNER_SELF,
    OWNER_UNKNOWN,
    AnalysisItem,
    ConversationAnalysis,
    DateResolution,
    DueDate,
    Participant,
    SpeechAct,
)
from app.models.domain import Session
from app.models.people import LabelMeans, Person
from app.models.tasks import Task, TaskStatus
from app.repositories.json_repo import JsonRepository
from app.services.attribution import OwnerEvidence
from app.services.people import PersonService
from app.services.tasks import TaskService


@pytest.fixture
def tasks_repo(tmp_path) -> JsonRepository[Task]:
    return JsonRepository(tmp_path / "tasks.json", Task)


@pytest.fixture
def people(tmp_path) -> PersonService:
    return PersonService(people=JsonRepository(tmp_path / "people.json", Person))


@pytest.fixture
def service(tasks_repo, people) -> TaskService:
    return TaskService(tasks=tasks_repo, people=people)


def make_session(day: int = 19) -> Session:
    return Session(
        user_id="manan",
        tz="Asia/Kolkata",
        started_at=datetime(2026, 11, day, 11, 30, tzinfo=UTC),
        transcript="...",
    )


def item(
    title: str = "Send the compliance forms",
    *,
    owner: str = OWNER_SELF,
    act: SpeechAct = SpeechAct.COMMITMENT,
) -> AnalysisItem:
    return AnalysisItem(
        title=title,
        act=act,
        owner=owner,
        source_quote=f"I'll handle {title.lower()}.",
        project="Investor pitch",
        confidence=0.9,
        due=DueDate(resolution=DateResolution.NONE),
    )


def analysis(session: Session, *, items=None, participants=None):
    return ConversationAnalysis(
        id=session.id,
        session_id=session.id,
        items=items or [],
        participants=[Participant(name=n) for n in (participants or [])],
    )


async def one_task(service: TaskService) -> Task:
    tasks = await service.list_tasks(user_id="manan")
    assert len(tasks) == 1, [t.title for t in tasks]
    return tasks[0]


# --- a user's answer is an answer -------------------------------------------


async def test_an_unresolved_owner_is_a_question(service: TaskService) -> None:
    """The state this exists to resolve."""
    session = make_session()
    await service.create_from_analysis(
        session,
        analysis(session, items=[item()], participants=["Pulkit", "Manan"]),
    )

    task = await one_task(service)
    assert task.owner == OWNER_UNKNOWN
    assert OwnerEvidence(task.owner_evidence).should_ask
    assert task.owner_candidates


async def test_answering_it_stops_the_asking(service: TaskService) -> None:
    """The defect.

    `update` set the owner string and left the evidence reading
    `unresolved_speaker`, so a task a person had already settled still
    answered `should_ask` and still carried its candidate list - the app
    would keep putting a question that had been answered. Two blocks below,
    the same method marks a date the user sets as CONFIDENT "by definition".
    """
    session = make_session()
    await service.create_from_analysis(
        session,
        analysis(session, items=[item()], participants=["Pulkit", "Manan"]),
    )
    task = await one_task(service)

    updated = await service.update(task.id, owner="Pulkit")

    assert updated.owner == "Pulkit"
    assert OwnerEvidence(updated.owner_evidence) is OwnerEvidence.USER_ASSIGNED
    assert not OwnerEvidence(updated.owner_evidence).should_ask
    assert OwnerEvidence(updated.owner_evidence).is_attributed
    # The question is settled, so the alternatives are not re-offered.
    assert updated.owner_candidates == []


async def test_saying_you_do_not_know_either_is_not_an_attribution(
    service: TaskService,
) -> None:
    """Clearing the owner is an answer, but it must not claim to be one."""
    session = make_session()
    await service.create_from_analysis(
        session, analysis(session, items=[item(owner="Pulkit")])
    )
    task = await one_task(service)

    updated = await service.update(task.id, owner="")

    assert updated.owner == OWNER_UNKNOWN
    assert OwnerEvidence(updated.owner_evidence) is OwnerEvidence.UNKNOWN
    assert not OwnerEvidence(updated.owner_evidence).is_attributed


def test_only_a_person_is_authoritative() -> None:
    """`STATED_ALONE` comes closest and still is not it: the user said who
    was in the room, not who spoke the sentence."""
    assert OwnerEvidence.USER_ASSIGNED.is_authoritative
    assert not OwnerEvidence.STATED_ALONE.is_authoritative
    assert not OwnerEvidence.NAMED.is_authoritative
    assert not OwnerEvidence.SOLE_SPEAKER.is_authoritative


# --- inference does not overrule a person ------------------------------------


async def test_a_later_conversation_cannot_reassign_a_settled_task(
    service: TaskService, tasks_repo
) -> None:
    """The second defect, and the one with teeth.

    `current.edited` guards the owner *string*; the `owner_person_id` branch
    guarded nothing. The ledger reads the person link before the string
    (`classify_person(person) or classify(...)`), so an inference could move
    a task the user had settled into somebody else's column while the name
    they typed stayed put.
    """
    first = make_session(day=19)
    await service.create_from_analysis(
        first,
        analysis(first, items=[item()], participants=["Pulkit", "Manan"]),
    )
    task = await one_task(service)
    await service.update(task.id, owner="Pulkit")
    settled = await tasks_repo.get(task.id)
    chosen_person = settled.owner_person_id

    # The same work mentioned again, this time naming somebody else.
    second = make_session(day=20)
    await service.create_from_analysis(
        second,
        analysis(
            second,
            items=[item(owner="Dinesh")],
            participants=["Dinesh", "Manan"],
        ),
    )

    after = await tasks_repo.get(task.id)
    assert after.owner == "Pulkit"
    assert after.owner_person_id == chosen_person


async def test_an_unsettled_task_still_learns_from_a_later_mention(
    service: TaskService, tasks_repo
) -> None:
    """The guard must not freeze attribution for everyone else.

    Filling in a name a later conversation supplied is the point of the alias
    learning; only a human answer is protected from it.
    """
    first = make_session(day=19)
    await service.create_from_analysis(
        first,
        analysis(first, items=[item()], participants=["Pulkit", "Manan"]),
    )
    task = await one_task(service)
    assert task.owner == OWNER_UNKNOWN

    second = make_session(day=20)
    await service.create_from_analysis(
        second, analysis(second, items=[item(owner="Pulkit")])
    )

    after = await tasks_repo.get(task.id)
    assert after.owner == "Pulkit"
    assert after.owner_person_id is not None


# --- counting how labels were earned -----------------------------------------


async def test_the_extractor_naming_someone_is_counted_as_a_name(
    service: TaskService, people: PersonService
) -> None:
    """A name in a transcript is not a voice, and the counter says so."""
    session = make_session()
    await service.create_from_analysis(
        session, analysis(session, items=[item(owner="Pulkit")])
    )

    person = next(
        p for p in await people.list_people("manan") if p.canonical_name == "Pulkit"
    )
    assert person.label_evidence.auto_named == 1
    assert person.label_evidence.voice_confirmed == 0


async def test_assigning_and_correcting_are_counted_apart(
    service: TaskService, people: PersonService, tasks_repo
) -> None:
    """Different facts about the product.

    Assigning where we had nothing is the correction flow working.
    Correcting an answer we gave is the pipeline being wrong, and it is the
    counter a prompt change should move.
    """
    session = make_session()
    await service.create_from_analysis(
        session,
        analysis(session, items=[item()], participants=["Pulkit", "Manan"]),
    )
    unresolved = await one_task(service)
    await service.update(unresolved.id, owner="Pulkit")

    pulkit = next(
        p for p in await people.list_people("manan") if p.canonical_name == "Pulkit"
    )
    assert pulkit.label_evidence.user_assigned == 1
    assert pulkit.label_evidence.user_corrected == 0

    # Now override an answer we did give.
    await service.update(unresolved.id, owner="Dinesh")
    dinesh = next(
        p for p in await people.list_people("manan") if p.canonical_name == "Dinesh"
    )
    assert dinesh.label_evidence.user_corrected == 1
    assert dinesh.label_evidence.user_assigned == 0


async def test_the_human_share_is_a_fraction_of_the_whole(
    service: TaskService, people: PersonService
) -> None:
    session = make_session()
    await service.create_from_analysis(
        session, analysis(session, items=[item(owner="Pulkit")])
    )
    task = await one_task(service)
    await service.update(task.id, owner="Pulkit")

    person = next(
        p for p in await people.list_people("manan") if p.canonical_name == "Pulkit"
    )
    # One auto_named from extraction, one user_corrected from the override.
    assert person.label_evidence.total == 2
    assert person.label_evidence.human_share == 0.5


async def test_a_person_with_no_labels_has_no_share(
    people: PersonService, tmp_path
) -> None:
    """Zero over zero is zero here, not a crash and not 100%."""
    person = Person(user_id="manan", canonical_name="Nobody")
    assert person.label_evidence.human_share == 0.0


async def test_counting_a_missing_person_is_not_an_error(
    people: PersonService,
) -> None:
    """A merged-away id resolving to nothing is normal, and an attribution
    that happened is not undone by failing to count it."""
    await people.record_label("no-such-person", LabelMeans.AUTO_NAMED)


# --- the report ---------------------------------------------------------------


async def test_the_report_counts_what_enrolment_could_address(
    service: TaskService,
) -> None:
    """The number ROADMAP.md promised and nothing produced.

    Only the loops where somebody said "I will" and we could not tell who -
    those are the ones an owner voiceprint could have settled. An owner that
    is simply absent is not a question a voiceprint answers.
    """
    session = make_session()
    await service.create_from_analysis(
        session,
        analysis(
            session,
            items=[
                item("Send the compliance forms"),
                item("Order the enclosure", owner=OWNER_UNKNOWN),
            ],
            participants=["Pulkit", "Manan"],
        ),
    )

    report = await service.attribution_quality("manan")
    assert report.unattributed_open == 2
    assert report.resolvable_by_owner_voice == 1


async def test_the_report_sums_labels_across_people(
    service: TaskService,
) -> None:
    session = make_session()
    await service.create_from_analysis(
        session,
        analysis(
            session,
            items=[item("A", owner="Pulkit"), item("B", owner="Dinesh")],
        ),
    )

    report = await service.attribution_quality("manan")
    assert report.totals.auto_named == 2
    assert report.totals.voice_confirmed == 0
    assert report.human_share == 0.0


async def test_the_report_names_people_we_keep_getting_wrong(
    service: TaskService, tasks_repo
) -> None:
    """Majority-human, and enough labels that it is not one out of one."""
    session = make_session()
    await service.create_from_analysis(
        session,
        analysis(
            session,
            items=[item("A"), item("B"), item("C")],
            participants=["Pulkit", "Manan"],
        ),
    )
    for task in await service.list_tasks(user_id="manan"):
        await service.update(task.id, owner="Pulkit")

    report = await service.attribution_quality("manan")
    assert report.people_needing_correction == ["Pulkit"]


async def test_one_correction_does_not_condemn_a_person(
    service: TaskService,
) -> None:
    session = make_session()
    await service.create_from_analysis(
        session,
        analysis(session, items=[item()], participants=["Pulkit", "Manan"]),
    )
    task = await one_task(service)
    await service.update(task.id, owner="Pulkit")

    report = await service.attribution_quality("manan")
    assert report.people_needing_correction == []


async def test_a_completed_task_is_not_outstanding_work(
    service: TaskService,
) -> None:
    session = make_session()
    await service.create_from_analysis(
        session,
        analysis(session, items=[item()], participants=["Pulkit", "Manan"]),
    )
    task = await one_task(service)
    await service.update(task.id, status=TaskStatus.DONE)

    report = await service.attribution_quality("manan")
    assert report.unattributed_open == 0
