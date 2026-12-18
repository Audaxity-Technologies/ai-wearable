"""P6: routines counted from the records, and a profile that cites its evidence.

Routines involve no model, so they are tested exactly. Profile answers are
scripted: each test pins one rule about what the code keeps of them.
"""

from __future__ import annotations

import datetime as dt
import json
from pathlib import Path

import pytest
from httpx import AsyncClient

from app.container import Container
from app.models.analysis import ConversationAnalysis
from app.models.ask import SourceKind
from app.models.domain import Participation, Segment, Session, TranscriptSpan
from app.models.experiences import Experience
from app.models.memory import Memory, MemoryBasis
from app.models.places import CoarsePlace, SessionPlace
from app.models.profile import ProfileLine, ProfileState, Routine, RoutineStatus
from app.models.tasks import Task
from app.models.utterances import Utterance
from app.repositories.json_repo import JsonRepository
from app.services.llm.fake_driver import FakeLLMDriver
from app.services.profile import ProfileService, is_statement, similarity
from app.services.retrieval import RetrievalService
from app.services.routines import Occurrence, mine_routines
from app.services.utterances import UtteranceService

USER = "u-1"
IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
MONDAY = dt.datetime(2026, 1, 5, 10, 0, tzinfo=IST)


def _weekly(n: int, *, start: dt.datetime = MONDAY, every: int = 7, prefix: str = "c",
            people: tuple[str, ...] = ("Riya",), place: str | None = "V-Hub") -> list[Occurrence]:
    return [
        Occurrence(f"{prefix}{i}", start + dt.timedelta(days=every * i), frozenset(people), place)
        for i in range(n)
    ]


def _mine(occs: list[Occurrence], now: dt.datetime) -> list[Routine]:
    return mine_routines(occs, user_id=USER, tz="Asia/Kolkata", now=now)


# --- routines ---------------------------------------------------------------


def test_a_weekly_meeting_is_one_routine_not_one_per_person_and_place() -> None:
    occs = _weekly(6)
    routines = _mine(occs, now=MONDAY + dt.timedelta(days=37))
    assert len(routines) == 1
    r = routines[0]
    assert (r.weekday, r.hour, r.people, r.place) == (0, 10.0, ["Riya"], "V-Hub")
    assert r.status is RoutineStatus.ACTIVE
    assert r.session_ids == [o.session_id for o in occs]
    assert r.description.startswith("Mondays around 10:00 with Riya at V-Hub, almost every week")
    assert r.next_expected == MONDAY + dt.timedelta(days=42)


def test_twice_is_not_a_routine() -> None:
    assert _mine(_weekly(2), now=MONDAY + dt.timedelta(days=8)) == []


def test_three_times_in_one_week_is_not_a_weekly_routine() -> None:
    occs = [Occurrence(f"c{i}", MONDAY + dt.timedelta(hours=i), frozenset({"Riya"}), None)
            for i in range(3)]
    assert _mine(occs, now=MONDAY + dt.timedelta(days=1)) == []


def test_a_routine_that_stopped_is_kept_and_marked_lapsed() -> None:
    occs = _weekly(5)
    r = _mine(occs, now=MONDAY + dt.timedelta(days=28 + 15))[0]
    assert r.status is RoutineStatus.LAPSED
    assert r.next_expected is None
    assert "not since 2 February" in r.description


def test_a_routine_that_moved_day_says_what_it_replaced() -> None:
    mondays = _weekly(5, prefix="m")
    tuesdays = _weekly(4, start=MONDAY + dt.timedelta(days=36), prefix="t")
    routines = _mine(mondays + tuesdays, now=MONDAY + dt.timedelta(days=60))
    active = [r for r in routines if r.status is RoutineStatus.ACTIVE]
    assert len(active) == 1 and active[0].weekday == 1
    assert "before that, Mondays until February" in active[0].description


def test_a_place_that_changed_is_told_in_order() -> None:
    occs = _weekly(3, place="V-Hub") + _weekly(3, start=MONDAY + dt.timedelta(days=21),
                                               prefix="d", place="HSR office")
    r = _mine(occs, now=MONDAY + dt.timedelta(days=36))[0]
    assert "at V-Hub, then HSR office from January" in r.description


def test_the_afternoons_at_an_office_are_not_a_routine() -> None:
    """Measured on the bench: 'around four, varying days, every five weeks'."""
    occs = [Occurrence(f"c{i}", MONDAY + dt.timedelta(days=36 * i + i, hours=6),
                       frozenset({"Riya"}), "HSR") for i in range(4)]
    assert _mine(occs, now=MONDAY + dt.timedelta(days=150)) == []


def test_routine_ids_survive_re_mining() -> None:
    a = _mine(_weekly(4), now=MONDAY + dt.timedelta(days=22))[0]
    b = _mine(_weekly(5), now=MONDAY + dt.timedelta(days=29))[0]
    assert a.id == b.id


# --- statements and similarity ----------------------------------------------


@pytest.mark.parametrize("text", [
    "Kabir: Lesson for me: never pay an agency a hundred percent upfront.",
    "I always reply to suppliers the same day.",
    "Honestly I don't like long calls.",
    "My cofounder Riya handles pricing.",
    "mujhe subah ki meetings pasand hain",
    "मुझे चाय पसंद है",
])
def test_statements_about_oneself_are_candidates(text: str) -> None:
    assert is_statement(text)


@pytest.mark.parametrize("text", [
    "The quote is one point two lakh.",
    "Let's meet on Tuesday.",
])
def test_ordinary_lines_are_not(text: str) -> None:
    assert not is_statement(text)


def test_similarity_ignores_small_words() -> None:
    assert similarity("You pay agencies in milestones", "you pay the agencies in milestones") == 1.0
    assert similarity("You pay agencies in milestones", "You call Maa on Sundays") < 0.3


# --- the cited profile -------------------------------------------------------

LINES = {
    "c1": (MONDAY, [
        "Kabir: Lesson for me: never pay an agency a hundred percent upfront. Milestones only.",
        "Riya: I always want the numbers before a call.",
    ]),
    "c2": (MONDAY + dt.timedelta(days=7), [
        "Kabir: I prefer to decide pricing after a week of data.",
    ]),
    "c3": (MONDAY + dt.timedelta(days=14), ["Kabir: Standup done."]),
}


@pytest.fixture
async def world(tmp_path: Path) -> dict:
    repos = {
        "lines": JsonRepository(tmp_path / "p.json", ProfileLine),
        "routines": JsonRepository(tmp_path / "r.json", Routine),
        "state": JsonRepository(tmp_path / "ps.json", ProfileState),
        "sessions": JsonRepository(tmp_path / "s.json", Session),
        "utterances": JsonRepository(tmp_path / "u.json", Utterance),
        "experiences": JsonRepository(tmp_path / "x.json", Experience),
    }
    index = UtteranceService(utterances=repos["utterances"])
    for sid, (at, lines) in LINES.items():
        session = Session(
            id=sid, user_id=USER, tz="Asia/Kolkata", started_at=at.astimezone(dt.UTC),
            transcript="\n".join(lines),
            participants=[Participation(person_id="p-riya", name="Riya")],
            places=[SessionPlace(place=CoarsePlace(label="V-Hub"), seconds=60)],
        )
        await repos["sessions"].put(session)
        await index.rebuild_for_session(session, [Segment(
            id=f"g-{sid}", session_id=sid, user_id=USER, seq=0, started_at=session.started_at,
            duration_s=20, mime_type="audio/m4a", size_bytes=1, blob_key=f"b-{sid}",
            spans=[TranscriptSpan(start_s=i * 10.0, end_s=i * 10.0 + 8, text=t)
                   for i, t in enumerate(lines)],
        )])
    return repos


def _service(world: dict, *answers: dict) -> tuple[ProfileService, FakeLLMDriver]:
    llm = FakeLLMDriver(responses=[json.dumps(a) for a in answers] or [json.dumps({"lines": []})])
    return ProfileService(
        lines=world["lines"], routines=world["routines"], state=world["state"],
        sessions=world["sessions"], utterances=world["utterances"],
        experiences=world["experiences"], llm=llm,
        clock=lambda: MONDAY + dt.timedelta(days=15),
    ), llm


def _labels(llm: FakeLLMDriver) -> dict[str, str]:
    """L-label -> the line's text, from what the model was shown."""
    out = {}
    for row in llm.calls[-1][1].splitlines():
        if row.startswith("L") and ":" in row:
            label, text = row.split(":", 1)
            out[label] = text
    return out


async def test_the_model_sees_routines_people_and_only_statement_lines(world: dict) -> None:
    service, llm = _service(world, {"lines": []})
    report = await service.refresh(USER)
    assert report.routines == 1 and report.called_model
    shown = llm.calls[-1][1]
    assert "Mondays around 10:00 with Riya at V-Hub" in shown
    assert "Riya: 3 conversations" in shown
    assert "never pay an agency" in shown and "Standup done" not in shown


async def test_a_line_keeps_its_evidence_copied_from_the_index(world: dict) -> None:
    answer = {"lines": [{"section": "how you decide",
                         "text": "You pay agencies in milestones, never all upfront.",
                         "cites": ["L1"], "quote_from": "L1"}]}
    service, _ = _service(world, answer)
    report = await service.refresh(USER)
    assert report.added == 1
    [line] = await service.profile(USER)
    assert line.quote == LINES["c1"][1][0]
    assert [e.session_id for e in line.evidence] == ["c1"]
    assert line.support == 1 and line.tentative
    assert line.basis is MemoryBasis.PROPOSED


async def test_lines_citing_nothing_shown_are_dropped(world: dict) -> None:
    answer = {"lines": [
        {"section": "values", "text": "You are cautious by nature.", "cites": []},
        {"section": "values", "text": "You value honesty.", "cites": ["L99"]},
    ]}
    service, _ = _service(world, answer)
    report = await service.refresh(USER)
    assert report.added == 0 and report.rejected == {"cites nothing shown": 2}


async def test_a_figure_not_in_its_sources_drops_the_line(world: dict) -> None:
    answer = {"lines": [{"section": "how you decide",
                         "text": "You wait 10 days of data before pricing.", "cites": ["L3"]}]}
    service, _ = _service(world, answer)
    report = await service.refresh(USER)
    assert report.rejected == {"figure not in its sources": 1}


async def test_a_routine_citation_counts_its_conversations(world: dict) -> None:
    answer = {"lines": [{"section": "rhythms", "text": "You meet Riya on Monday mornings.",
                         "cites": ["r1"]}]}
    service, _ = _service(world, answer)
    await service.refresh(USER)
    [line] = await service.profile(USER)
    assert line.support == 3 and not line.tentative and len(line.routine_ids) == 1


async def test_a_removed_line_is_never_written_again(world: dict) -> None:
    answer = {"lines": [{"section": "how you decide",
                         "text": "You pay agencies in milestones.", "cites": ["L1"]}]}
    service, llm = _service(world, answer)
    await service.refresh(USER)
    [line] = await service.profile(USER)
    await service.remove(line.id, user_id=USER)
    assert await service.profile(USER) == []

    report = await service.refresh(USER)  # the removal is new: the model is asked
    assert "never write these again" in llm.calls[-1][1]
    assert report.rejected == {"like a line you removed": 1}
    assert await service.profile(USER) == []
    assert len(await service.profile(USER, include_retired=True)) == 1


async def test_the_same_thing_again_adds_evidence_not_a_line(world: dict) -> None:
    first = {"lines": [{"section": "how you decide",
                        "text": "You decide pricing after a week of data.", "cites": ["L3"]}]}
    again = {"lines": [{"section": "how you decide",
                        "text": "You decide pricing after a week of data.", "cites": ["L1", "L3"]}]}
    service, _ = _service(world, first, again)
    await service.refresh(USER)
    report = await service.refresh(USER, force=True)
    assert report.updated == 1 and report.added == 0
    [line] = await service.profile(USER)
    assert {e.session_id for e in line.evidence} == {"c1", "c2"}


async def test_a_replacement_retires_the_old_line(world: dict) -> None:
    first = {"lines": [{"section": "work", "text": "You work from V-Hub.", "cites": ["r1"]}]}
    second = {"lines": [{"section": "work", "text": "You moved to the HSR office.",
                         "cites": ["r1"], "replaces": "P1"}]}
    service, _ = _service(world, first, second)
    await service.refresh(USER)
    report = await service.refresh(USER, force=True)
    assert report.superseded == 1
    [live] = await service.profile(USER)
    assert live.text == "You moved to the HSR office."
    old = [r for r in await service.profile(USER, include_retired=True) if r.is_retired]
    assert old[0].superseded_by == live.id


async def test_nothing_new_means_no_model_call(world: dict) -> None:
    service, llm = _service(world, {"lines": []})
    await service.refresh(USER)
    await service.refresh(USER)
    assert len(llm.calls) == 1


async def test_an_unparseable_answer_leaves_the_routines_standing(world: dict) -> None:
    service, _ = _service(world)
    service._llm = FakeLLMDriver(responses=["not json"])
    report = await service.refresh(USER)
    assert report.error and report.routines == 1
    assert len(await service.routines(USER)) == 1


async def test_forgetting_a_conversation_takes_its_lines_and_routines(world: dict) -> None:
    answer = {"lines": [
        {"section": "how you decide", "text": "You pay agencies in milestones.", "cites": ["L1"]},
        {"section": "how you decide", "text": "You decide pricing after a week of data.",
         "cites": ["L1", "L3"]},
    ]}
    service, _ = _service(world, answer)
    await service.refresh(USER)
    deleted = await service.forget_session("c1")
    assert deleted == 1
    [left] = await service.profile(USER)
    assert [e.session_id for e in left.evidence] == ["c2"] and left.support == 1
    assert await service.routines(USER) == []


async def test_the_person_is_never_confused_with_who_they_talk_to(world: dict) -> None:
    from app.models.people import Person
    people = JsonRepository(world["lines"]._path.parent / "people.json", Person)
    await people.put(Person(id="p-self", user_id=USER, canonical_name="Kabir", is_self=True))
    service, llm = _service(world, {"lines": []})
    service._people = people
    await service.refresh(USER)
    shown = _labels(llm)
    assert any("(the person)" in t and "Lesson for me" in t for t in shown.values())
    assert any("(someone else)" in t and "Riya: I always" in t for t in shown.values())


async def test_retrieval_offers_routines_and_profile_lines(world: dict, tmp_path: Path) -> None:
    answer = {"lines": [{"section": "how you decide",
                         "text": "You pay agencies in milestones.", "cites": ["L1"]}]}
    service, _ = _service(world, answer)
    await service.refresh(USER)
    retrieval = RetrievalService(
        sessions=world["sessions"],
        analyses=JsonRepository(tmp_path / "a.json", ConversationAnalysis),
        memories=JsonRepository(tmp_path / "m.json", Memory),
        tasks=JsonRepository(tmp_path / "t.json", Task),
        routines=world["routines"], profile=world["lines"],
    )
    kinds = {i.kind for i in (await retrieval.retrieve("when do I meet Riya", user_id=USER)).items}
    assert SourceKind.ROUTINE in kinds
    found = (await retrieval.retrieve("how do I pay agencies", user_id=USER)).items
    assert found[0].kind is SourceKind.PROFILE and found[0].quotes


# --- the API ----------------------------------------------------------------


async def test_profile_routes(client: AsyncClient, container: Container) -> None:
    params = {"user_id": "dev-user"}
    empty = (await client.get("/v1/profile", params=params)).json()
    assert empty == {"lines": [], "routines": []}

    row = await container.profile_service._lines.put(ProfileLine(
        user_id="dev-user", section="preferences", text="You prefer mornings."))
    confirmed = (await client.post(f"/v1/profile/lines/{row.id}/confirm", params=params)).json()
    assert confirmed["basis"] == "decided"
    removed = (await client.post(f"/v1/profile/lines/{row.id}/remove", params=params)).json()
    assert removed["retired_reason"] == "removed by you"
    assert (await client.get("/v1/profile", params=params)).json()["lines"] == []
    missing = await client.post("/v1/profile/lines/nope/remove", params=params)
    assert missing.status_code == 404

    other = await container.profile_service._lines.put(ProfileLine(
        user_id="someone-else", section="preferences", text="Theirs."))
    assert (await client.post(f"/v1/profile/lines/{other.id}/remove",
                              params=params)).status_code == 404

    report = (await client.post("/v1/profile/refresh", params=params)).json()
    assert report["routines"] == 0


async def test_a_rule_the_person_said_is_kept_even_if_the_model_leaves_it_out(
    world: dict,
) -> None:
    from app.models.people import Person
    people = JsonRepository(world["lines"]._path.parent / "people.json", Person)
    await people.put(Person(id="p-self", user_id=USER, canonical_name="Kabir", is_self=True))
    service, _ = _service(world, {"lines": []})
    service._people = people
    report = await service.refresh(USER)
    assert report.kept_said == 1
    [line] = await service.profile(USER)
    assert line.quote == LINES["c1"][1][0]  # Kabir's lesson; never Riya's "I always"
    assert line.text.startswith('In your words: "Lesson for me: never pay an agency')


async def test_without_a_known_self_nobody_s_words_are_assumed_theirs(world: dict) -> None:
    service, _ = _service(world, {"lines": []})
    report = await service.refresh(USER)
    assert report.kept_said == 0 and await service.profile(USER) == []


async def test_a_line_already_on_the_rule_gains_the_quote_instead(world: dict) -> None:
    from app.models.people import Person
    people = JsonRepository(world["lines"]._path.parent / "people.json", Person)
    await people.put(Person(id="p-self", user_id=USER, canonical_name="Kabir", is_self=True))
    answer = {"lines": [{"section": "how you decide",
                         "text": "You pay agencies in milestones.", "cites": ["L1"]}]}
    service, _ = _service(world, answer)
    service._people = people
    report = await service.refresh(USER)
    assert report.kept_said == 0
    [line] = await service.profile(USER)
    assert line.text == "You pay agencies in milestones." and line.quote == LINES["c1"][1][0]


async def test_groq_sends_reasoning_effort_and_retries_malformed_json() -> None:
    import httpx

    from app.core.errors import LLMError
    from app.services.llm.groq_driver import GroqLLMDriver

    sent: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(400, json={"error": {"code": "json_validate_failed"}})

    driver = GroqLLMDriver(api_key="k", model="openai/gpt-oss-20b", reasoning_effort="low",
                           transport=httpx.MockTransport(handler))
    with pytest.raises(LLMError) as caught:
        await driver.complete_json(system="json", user="x")
    assert caught.value.retryable
    assert sent[0]["reasoning_effort"] == "low"


async def test_a_line_that_merely_cites_the_rule_does_not_hide_it(world: dict) -> None:
    from app.models.people import Person
    people = JsonRepository(world["lines"]._path.parent / "people.json", Person)
    await people.put(Person(id="p-self", user_id=USER, canonical_name="Kabir", is_self=True))
    answer = {"lines": [{"section": "work", "text": "You make launch films in-house.",
                         "cites": ["L1"]}]}
    service, _ = _service(world, answer)
    service._people = people
    report = await service.refresh(USER)
    assert report.kept_said == 1
    quotes = {line.quote for line in await service.profile(USER)}
    assert LINES["c1"][1][0] in quotes


async def test_a_quote_pinned_to_a_line_it_does_not_match_is_dropped(world: dict) -> None:
    answer = {"lines": [{"section": "preferences", "text": "You take long weekends off.",
                         "cites": ["L1"], "quote_from": "L1"}]}
    service, _ = _service(world, answer)
    report = await service.refresh(USER)
    [line] = await service.profile(USER)
    assert line.quote is None and report.rejected == {"quote unlike its line": 1}


async def _with_experiences(world: dict, *rows: Experience) -> None:
    for row in rows:
        await world["experiences"].put(row)


@pytest.mark.parametrize(("experiences", "kept"), [
    # One decision is news, not who someone is.
    ([Experience(user_id=USER, decision="Offered Meera a full-time job")], False),
    # A lesson drawn from it is.
    ([Experience(user_id=USER, decision="Paid FrameWorks upfront",
                 lesson="Pay agencies in milestones")], True),
    # So is the same kind of choice twice.
    ([Experience(user_id=USER, decision="Tested the launch film in-house"),
      Experience(user_id=USER, decision="Tested the brand refresh in-house")], True),
])
async def test_a_line_must_rest_on_more_than_one_event(
    world: dict, experiences: list[Experience], kept: bool
) -> None:
    await _with_experiences(world, *experiences)
    cites = [f"x{i}" for i in range(1, len(experiences) + 1)]
    answer = {"lines": [{"section": "how you decide", "text": "You try things in-house first.",
                         "cites": cites}]}
    service, _ = _service(world, answer)
    report = await service.refresh(USER)
    assert (report.added == 1) is kept
    if not kept:
        assert report.rejected == {"one event, not a pattern": 1}


async def test_people_are_shown_with_what_their_conversations_were_about(world: dict) -> None:
    for sid, title in (("c1", "Pricing call"), ("c2", "Monday standup")):
        session = await world["sessions"].get(sid)
        session.title = title
        await world["sessions"].put(session)
    service, llm = _service(world, {"lines": []})
    await service.refresh(USER)
    assert "Riya: 3 conversations" in llm.calls[-1][1]
    assert "talked about: Pricing call, Monday standup" in llm.calls[-1][1]


def test_similarity_sees_one_word_in_its_forms() -> None:
    lesson = "Lesson: don't underprice to win users. The serious ones pay."
    assert similarity(lesson, "You avoid underpricing your product.") >= 0.3


def test_a_distinctive_shared_word_ties_a_quote_to_its_line() -> None:
    from app.services.profile import says_like
    lesson = "Lesson: don't underprice to win users. The serious ones pay."
    assert says_like(lesson, "You avoid underpricing your product; you raise prices to reflect value.")
    # Measured: the model pinned the agency lesson to this line.
    assert not says_like(
        "Lesson for me: never pay an agency a hundred percent upfront. Milestones only.",
        "You take five days of complete rest, no laptop.",
    )
