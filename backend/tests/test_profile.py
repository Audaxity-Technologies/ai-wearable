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
            people: tuple[str, ...] = ("Manan",), place: str | None = "V-Hub") -> list[Occurrence]:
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
    assert (r.weekday, r.hour, r.people, r.place) == (0, 10.0, ["Manan"], "V-Hub")
    assert r.status is RoutineStatus.ACTIVE
    assert r.session_ids == [o.session_id for o in occs]
    assert r.description.startswith("Mondays around 10:00 with Manan at V-Hub, almost every week")
    assert r.next_expected == MONDAY + dt.timedelta(days=42)


def test_twice_is_not_a_routine() -> None:
    assert _mine(_weekly(2), now=MONDAY + dt.timedelta(days=8)) == []


def test_three_times_in_one_week_is_not_a_weekly_routine() -> None:
    occs = [Occurrence(f"c{i}", MONDAY + dt.timedelta(hours=i), frozenset({"Manan"}), None)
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
                       frozenset({"Manan"}), "HSR") for i in range(4)]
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
    "My cofounder Manan handles pricing.",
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
        "Manan: I always want the numbers before a call.",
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
            participants=[Participation(person_id="p-manan", name="Manan")],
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
    assert "Mondays around 10:00 with Manan at V-Hub" in shown
    assert "Manan: 3 conversations" in shown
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
    answer = {"lines": [{"section": "rhythms", "text": "You meet Manan on Monday mornings.",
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
    assert any("(someone else)" in t and "Manan: I always" in t for t in shown.values())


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
    kinds = {i.kind for i in (await retrieval.retrieve("when do I meet Manan", user_id=USER)).items}
    assert SourceKind.ROUTINE in kinds
    found = (await retrieval.retrieve("how do I pay agencies", user_id=USER)).items
    assert found[0].kind is SourceKind.PROFILE and found[0].quotes


# --- the API ----------------------------------------------------------------


async def test_profile_routes(client: AsyncClient, container: Container) -> None:
    params = {"user_id": "dev-user"}
    empty = (await client.get("/v1/profile", params=params)).json()
    assert empty == {"lines": [], "routines": [], "feelings": True}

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
    assert line.quote == LINES["c1"][1][0]  # Kabir's lesson; never Manan's "I always"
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
    assert "Manan: 3 conversations" in llm.calls[-1][1]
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


# --- whose words they are -----------------------------------------------------


async def _record(world: dict, sid: str, *spans: tuple[str | None, str]) -> None:
    """A real recording: no names in the text, only what the voice said."""
    at = MONDAY + dt.timedelta(days=3)
    session = Session(id=sid, user_id=USER, tz="Asia/Kolkata", started_at=at.astimezone(dt.UTC))
    await world["sessions"].put(session)
    await UtteranceService(utterances=world["utterances"]).rebuild_for_session(session, [Segment(
        id=f"g-{sid}", session_id=sid, user_id=USER, seq=0, started_at=session.started_at,
        duration_s=60, mime_type="audio/m4a", size_bytes=1, blob_key=f"b-{sid}",
        spans=[TranscriptSpan(start_s=i * 5.0, end_s=i * 5.0 + 4, text=text, speaker=speaker)
               for i, (speaker, text) in enumerate(spans)],
    )])


async def test_a_voice_match_says_whose_line_it_is(world: dict) -> None:
    await _record(
        world, "v1",
        ("self", "I never sign anything the same day."),
        ("voice:1", "I always sign on the spot."),
        (None, "I prefer to read it at home."),
    )
    service, llm = _service(world, {"lines": []})
    report = await service.refresh(USER)
    shown = list(_labels(llm).values())
    assert any("(the person) I never sign" in t for t in shown)
    assert any("(someone else) I always sign" in t for t in shown)
    assert any("] I prefer to read" in t for t in shown)  # not told: said so
    assert report.own_lines == 1
    # Kept in their words, with no name known and nothing from the model.
    assert [line.quote for line in await service.profile(USER)] == [
        "I never sign anything the same day."
    ]


async def test_more_is_read_from_lines_known_to_be_theirs(world: dict) -> None:
    await _record(
        world, "v2",
        ("self", "We are building the wearable in Noida this year."),
        ("self", "I will."),
        ("voice:1", "We are building a payments app in Pune."),
        ("self", "It always crashes on my phone somehow."),
    )
    service, llm = _service(world, {"lines": []})
    report = await service.refresh(USER)
    shown = " ".join(_labels(llm).values())
    assert "wearable in Noida" in shown
    assert "payments app" not in shown and "I will." not in shown
    # "always" about a phone is not a rule somebody lives by.
    assert report.kept_said == 0


async def test_strangers_never_crowd_out_the_person(world: dict) -> None:
    from app.services.profile import MAX_CANDIDATE_LINES
    await _record(
        world, "v3",
        ("self", "I prefer mornings for hard work."),
        *[("other", f"I always say thing number {n}.") for n in range(MAX_CANDIDATE_LINES + 5)],
    )
    service, llm = _service(world, {"lines": []})
    report = await service.refresh(USER)
    assert report.lines_shown == MAX_CANDIDATE_LINES
    assert any("(the person) I prefer mornings" in t for t in _labels(llm).values())


async def test_what_they_typed_is_theirs_and_a_request_is_not_a_fact(world: dict) -> None:
    from app.models.chat import ChatThread, ChatTurn, TurnRole
    threads = JsonRepository(world["lines"]._path.parent / "t.json", ChatThread)
    await threads.put(ChatThread(id="t1", user_id=USER, turns=[
        ChatTurn(role=TurnRole.USER, text="My cofounder is Pulkit and I prefer calls to email."),
        ChatTurn(role=TurnRole.USER, text="What did my boss say about the budget?"),
        ChatTurn(role=TurnRole.USER, text="Remind me to call my mother"),
        ChatTurn(role=TurnRole.ASSISTANT, text="I always answer from your words."),
    ]))
    service, llm = _service(world, {"lines": []})
    service._threads = threads
    await service.refresh(USER)
    shown = _labels(llm)
    [label] = [k for k, t in shown.items() if "Pulkit" in t]
    assert not any("boss" in t or "Remind" in t or "answer from" in t for t in shown.values())

    answer = {"lines": [{"section": "people", "text": "Pulkit is your cofounder.",
                         "cites": [label], "quote_from": label}]}
    service, _ = _service(world, answer)
    service._threads = threads
    await service.refresh(USER, force=True)
    [line] = await service.profile(USER)
    assert line.evidence[0].typed and line.evidence[0].session_id == "t1"


async def test_subjects_that_keep_coming_up_are_shown_with_what_was_taken_on(world: dict) -> None:
    from app.models.memory import MemoryKind
    folder = world["lines"]._path.parent
    memories = JsonRepository(folder / "m.json", Memory)
    tasks = JsonRepository(folder / "tasks.json", Task)
    for name, heard in (("Audaxity", ["c1", "c2", "c3"]), ("Lecture", ["c1", "c2"]), ("Once", ["c1"])):
        await memories.put(Memory(user_id=USER, kind=MemoryKind.PROJECT, key=f"project:{name}",
                                  name=name, content="x", source_session_ids=heard))
    await tasks.put(Task(user_id=USER, title="Send the deck", owner="self", act="commitment", project="audaxity"))
    await tasks.put(Task(user_id=USER, title="Book it", owner="Manan", act="commitment", project="Lecture"))
    answer = {"lines": [{"section": "work", "text": "You are working on Audaxity.", "cites": ["w1"]}]}
    service, llm = _service(world, answer)
    service._memories, service._tasks = memories, tasks
    report = await service.refresh(USER)
    shown = llm.calls[-1][1]
    assert "w1: Audaxity: 3 conversations; things they took on in it: 1" in shown
    assert "w2: Lecture: 2 conversations; things they took on in it: 0" in shown
    assert "Once" not in shown and report.subjects == 2
    [line] = await service.profile(USER)
    assert line.support == 3


async def test_an_empty_night_before_the_fix_is_read_again(world: dict) -> None:
    """Nights that found nothing were remembered as "nothing new"."""
    service, llm = _service(world, {"lines": []})
    await service.refresh(USER)
    state = await world["state"].get(USER)
    state.fingerprint = "written by an older version"
    await world["state"].put(state)
    assert (await service.refresh(USER)).called_model
    assert (await service.refresh(USER)).unchanged


async def test_the_account_s_own_name_is_the_person(container: Container) -> None:
    from app.models.people import Person
    from app.models.users import User
    user = await container.users_repo.put(User(id="u-9", email="k@example.com",
                                               display_name="Kabir Rao", password_hash="x"))
    await container.people_repo.put(Person(user_id=user.id, canonical_name="Kabir"))
    assert "kabir" in await container.profile_service._self_names(user.id)

# --- likes, wants, habits, decisions and feelings ----------------------------


async def _about(world: dict, *said: tuple[str, str], lines: list[tuple[str, str, str]],
                 service: ProfileService | None = None, **kwargs) -> tuple[ProfileService, object]:
    """Records `said`, lets the model answer `lines` (section, text, words of
    the line it cites), and returns what the code kept."""
    if said:
        await _record(world, f"n{len(await world['sessions'].list(user_id=USER))}", *said)
    peek, llm = _service(world, {"lines": []})
    for name, value in kwargs.items():
        setattr(peek, name, value)
    await peek.refresh(USER, force=True)
    labels = _labels(llm)
    answer = {"lines": [
        {"section": section, "text": text,
         "cites": [next(k for k, t in labels.items() if words in t)]}
        for section, text, words in lines
    ]}
    service, _ = _service(world, answer)
    for name, value in kwargs.items():
        setattr(service, name, value)
    return service, await service.refresh(USER, force=True)


async def _kept(service: ProfileService) -> dict[str, str]:
    return {line.section.value: line.text for line in await service.profile(USER)}


async def test_it_learns_decisions_likes_dislikes_habits_wants_and_facts(world: dict) -> None:
    service, report = await _about(
        world,
        ("self", "We decided to launch in March because exams end then."),
        ("self", "I love filter coffee in the morning."),
        ("self", "I can't stand calls without a warning."),
        ("self", "I go for a run every morning before work."),
        ("self", "I want to run a half marathon this year."),
        ("self", "I'm allergic to peanuts by the way."),
        lines=[
            ("decisions", "You decided to launch in March, because exams end then.", "launch in March"),
            ("what you like", "You love filter coffee in the morning.", "filter coffee"),
            ("what you don't like", "You can't stand calls without a warning.", "without a warning"),
            ("habits", "You run every morning before work.", "for a run"),
            ("what you want", "You want to run a half marathon this year.", "half marathon"),
            ("good to know", "You are allergic to peanuts.", "peanuts"),
        ],
    )
    assert report.rejected == {} and report.added == 6
    assert set(await _kept(service)) == {
        "decisions", "what you like", "what you don't like", "habits", "what you want", "good to know",
    }
    assert not any(line.unsure for line in await service.profile(USER))


async def test_someone_else_s_taste_is_not_theirs(world: dict) -> None:
    service, report = await _about(
        world, ("voice:1", "I hate spicy food."), ("self", "I prefer it mild as well honestly."),
        lines=[("what you don't like", "You hate spicy food.", "hate spicy")],
    )
    assert report.rejected == {"not known to be theirs": 1} and await _kept(service) == {}


async def test_before_the_voice_is_known_a_talk_alone_is_a_question(world: dict) -> None:
    async def alone(session: Session) -> bool:
        return session.id.startswith("n")

    service, _ = await _about(
        world, (None, "I love walking by the lake."), (None, "I felt really tired today."),
        lines=[("what you like", "You love walking by the lake.", "by the lake"),
               ("how you have been", "You said you were tired.", "really tired")],
        _alone=alone,
    )
    [line] = await service.profile(USER)
    assert line.section.value == "what you like" and line.unsure
    # A feeling is never kept on a "probably".


async def test_a_feeling_is_kept_only_when_it_was_said(world: dict) -> None:
    service, report = await _about(
        world, ("self", "I slept two hours and the investor said no."),
        ("self", "I'm worried about the exam results."),
        lines=[("how you have been", "You said you were sad.", "slept two hours"),
               ("on your mind", "You said you are worried about the exam results.", "exam results")],
    )
    assert report.rejected == {"a feeling they did not say": 1}
    assert list(await _kept(service)) == ["on your mind"]


async def test_feelings_fade_and_tastes_do_not(world: dict) -> None:
    service, _ = await _about(
        world, ("self", "I felt so drained after the investor calls."), ("self", "I love long train rides."),
        lines=[("how you have been", "You said you were drained after the investor calls.", "drained"),
               ("what you like", "You love long train rides.", "train rides")],
    )
    assert len(await service.profile(USER)) == 2
    now = service._clock() + dt.timedelta(days=60)
    service._clock = lambda: now
    report = await service.refresh(USER)
    assert report.faded == 1 and list(await _kept(service)) == ["what you like"]
    # Gone, not hidden: a retired copy would still be a record of it.
    assert len(await world["lines"].list(user_id=USER)) == 1


async def test_no_label_they_did_not_use(world: dict) -> None:
    service, report = await _about(
        world, ("self", "I prefer staying home to parties."), ("self", "I'm a perfectionist about slides, I know."),
        lines=[("what you like", "You are an introvert.", "staying home"),
               ("what matters to you", "You call yourself a perfectionist about slides.", "perfectionist")],
    )
    assert report.rejected == {"a label they did not use": 1}
    assert list(await _kept(service)) == ["what matters to you"]


async def test_liking_and_not_liking_are_never_the_same_line(world: dict) -> None:
    service, _ = await _about(
        world, ("self", "I like working from cafes."), ("self", "I don't like working from cafes on Mondays."),
        lines=[("what you like", "You like working from cafes.", "like working from cafes."),
               ("what you don't like", "You don't like working from cafes on Mondays.", "on Mondays")],
    )
    assert len(await _kept(service)) == 2


async def test_what_they_wrote_themselves_is_never_replaced(world: dict) -> None:
    await _record(world, "n1", ("self", "I love tea in the evening these days."))
    peek, llm = _service(world, {"lines": []})
    await peek.refresh(USER)
    [tea] = [label for label, text in _labels(llm).items() if "love tea" in text]
    service, llm = _service(world, {"lines": [
        {"section": "what you like", "text": "You love tea in the evening.", "cites": [tea], "replaces": "P1"}]})
    told = await service.tell(USER, "what you like", "  Strong   coffee ")
    again = await service.tell(USER, "what you like", "strong coffee")
    assert told.text == "Strong coffee" and again.id == told.id and told.told
    report = await service.refresh(USER, force=True)
    assert "Strong coffee" in llm.calls[-1][1]
    assert report.rejected == {"they wrote that line themselves": 1}
    assert [line.text for line in await service.profile(USER)] == ["Strong coffee"]


async def test_feelings_can_be_switched_off(world: dict) -> None:
    said = [("self", "I'm worried about the exam results."), ("self", "I love quiet libraries.")]
    lines = [("on your mind", "You said you are worried about the exam results.", "exam results"),
             ("what you like", "You love quiet libraries.", "libraries")]
    service, _ = await _about(world, *said, lines=lines)
    assert len(await _kept(service)) == 2
    assert await service.keep_feelings(USER, False) == 1
    assert list(await _kept(service)) == ["what you like"]
    service, report = await _about(world, lines=lines[:1])
    assert report.rejected == {"feelings are switched off": 1}
    assert list(await _kept(service)) == ["what you like"] and not await service.keeps_feelings(USER)


async def test_telling_it_and_the_feelings_switch_over_the_api(client: AsyncClient) -> None:
    params = {"user_id": "dev-user"}
    told = await client.post("/v1/profile/lines", params=params,
                             json={"section": "what you don't like", "text": "Late-night calls"})
    assert told.status_code == 201 and told.json()["told"] is True
    bad = await client.post("/v1/profile/lines", params=params, json={"section": "zodiac", "text": "Leo"})
    assert bad.status_code == 422
    await client.post("/v1/profile/lines", params=params,
                      json={"section": "how you have been", "text": "Tired but happy"})
    off = await client.put("/v1/profile/feelings", params=params, json={"keep": False})
    assert off.json() == {"keep": False}
    view = (await client.get("/v1/profile", params=params)).json()
    assert view["feelings"] is False and [line["text"] for line in view["lines"]] == ["Late-night calls"]


async def test_only_one_spoke_is_about_voices_not_names_in_the_words() -> None:
    from app.models.analysis import Participant
    from app.services.attribution import only_one_spoke
    session = Session(id="s", user_id=USER, tz="Asia/Kolkata", started_at=MONDAY)

    def talk(*who: tuple[str, bool]) -> ConversationAnalysis:
        return ConversationAnalysis(id="s", session_id="s", summary="x", participants=[
            Participant(name=name, speaking=speaking) for name, speaking in who])

    assert only_one_spoke(talk(("self", True), ("Maa", False)), session, names=[])
    assert only_one_spoke(talk(("Kabir", True)), session, names=["Kabir"])
    assert not only_one_spoke(talk(("self", True), ("Maa", True)), session, names=[])
    assert not only_one_spoke(None, session, names=[])

async def test_a_voice_not_placed_is_a_question_unless_another_was_heard(world: dict) -> None:
    """Their voice is known, and this short line fell just under the bar."""
    async def alone(session: Session) -> bool:
        return True

    lines = [("what you like", "You love walking by the lake.", "by the lake")]
    said = (None, "I love walking by the lake.")
    service, _ = await _about(world, said, ("self", "Anyway, that is all for today."),
                              lines=lines, _alone=alone)
    [line] = await service.profile(USER)
    assert line.unsure


async def test_a_voice_not_placed_is_nobody_s_when_another_was_heard(world: dict) -> None:
    async def alone(session: Session) -> bool:
        return True

    service, report = await _about(
        world, (None, "I love walking by the lake."), ("voice:1", "I never go there myself."),
        lines=[("what you like", "You love walking by the lake.", "never go there")], _alone=alone)
    assert await _kept(service) == {} and report.rejected == {"not known to be theirs": 1}
