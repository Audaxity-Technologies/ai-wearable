"""Whose promise it is, from the voice to the reminder.

The case that started this: a professor on the phone near the recorder said
"I will submit it tomorrow", and it became the user's task with an alarm.
"""

from __future__ import annotations

import datetime as dt

import pytest
from httpx import AsyncClient

from app.models.actions import ActionStatus
from app.models.analysis import (
    AnalysisItem,
    ConversationAnalysis,
    DateResolution,
    DueDate,
    Participant,
    SpeechAct,
)
from app.models.domain import (
    Participation,
    ParticipationRole,
    Segment,
    SegmentStatus,
    SessionStatus,
    TranscriptSpan,
)
from app.models.people import Person
from app.models.utterances import Utterance
from app.services.attribution import OwnerEvidence, attribute, resolve_owner
from tests.test_voice_and_account import StubVoiceDriver, _onehot, make_session

COMMIT, ASK, NEED = SpeechAct.COMMITMENT, SpeechAct.ASSIGNMENT, SpeechAct.REQUIREMENT
E = OwnerEvidence


def item(quote: str, act=COMMIT, owner="self", title="Submit the lab report") -> AnalysisItem:
    return AnalysisItem(title=title, act=act, owner=owner, source_quote=quote, confidence=0.9)


def talk(transcript: str, *speakers: str, enrolled: bool = True):  # noqa: ANN201
    session = make_session(transcript)
    session.owner_voice_known = enrolled
    return session, ConversationAnalysis(
        id=session.id, session_id=session.id,
        participants=[Participant(name=n, speaking=True) for n in speakers],
    )


PHONE = (
    "[Speaker 1] I will submit the lab report tomorrow.\n"
    "[You] Okay, I will bring the slides.\n"
    "[Speaker 1] Can you book the seminar room?"
)


@pytest.mark.parametrize(
    ("transcript", "it", "owner", "evidence"),
    [
        # Two people, one of them the user.
        (PHONE, item("I will submit the lab report tomorrow"), "Someone else", E.OTHER_VOICE),
        (PHONE, item("I will bring the slides"), "self", E.VOICE),
        (PHONE, item("Can you book the seminar room", ASK, "unknown"), "self", E.ADDRESSED),
        # The user asks somebody else.
        ("[You] Can you book the room?\n[Speaker 1] Sure.", item("Can you book the room", ASK, "unknown"), "Someone else", E.OTHER_VOICE),
        ("[You] Can you book the room?\n[Pulkit] Sure.", item("Can you book the room", ASK, "unknown"), "Pulkit", E.ADDRESSED),
        # The model says "unknown" about a promise whose speaker we heard.
        (PHONE, item("I will submit the lab report tomorrow", owner="unknown"), "Someone else", E.OTHER_VOICE),
        # Three voices: "you" could be either of the other two.
        ("[Speaker 1] Can you book the room?\n[Speaker 2] Hm.\n[You] Okay.", item("Can you book the room", ASK, "unknown"), "unknown", E.UNRESOLVED_SPEAKER),
        # Heard, never spoke: their promise is theirs, a request is a question.
        ("[Speaker 1] I will mark the papers.", item("I will mark the papers"), "Someone else", E.OTHER_VOICE),
        ("[Speaker 1] You must hand it in by Friday.", item("You must hand it in by Friday", ASK, "unknown"), "unknown", E.UNRESOLVED_SPEAKER),
        ("[Speaker 1] We need to hand it in by Friday.", item("We need to hand it in by Friday", NEED, "group"), "unknown", E.UNRESOLVED_SPEAKER),
        # An untagged line is never the user's just because nobody else is named.
        ("I will submit the lab report.", item("I will submit the lab report"), "unknown", E.UNRESOLVED_SPEAKER),
        ("[Speaker 1] Hello there.\nI will submit it.", item("I will submit it"), "unknown", E.UNRESOLVED_SPEAKER),
        # ...unless every voice that was recognised is theirs.
        ("[You] Right, a note to myself.\nI will submit it.", item("I will submit it"), "self", E.SOLE_SPEAKER),
        # Named and shared are left alone.
        (PHONE, item("Okay", owner="Meera"), "Meera", E.NAMED),
        (PHONE, item("Okay", NEED, "group"), "group", E.GROUP),
    ],
)
def test_whose_it_is(transcript, it, owner, evidence) -> None:
    session, analysis = talk(transcript)
    assert resolve_owner(it, analysis, session)[:2] == (owner, evidence)


def test_nobody_enrolled_keeps_the_assumption_and_marks_it() -> None:
    session, analysis = talk("I will submit it.", enrolled=False)
    assert resolve_owner(item("I will submit it"), analysis, session)[:2] == ("self", E.SOLE_SPEAKER)


def test_saying_who_was_there_names_the_only_other_voice() -> None:
    session, analysis = talk(PHONE)
    session.participants = [Participation(person_id="p", name="Prof Rao")]
    promise = item("I will submit the lab report tomorrow")
    assert resolve_owner(promise, analysis, session)[0] == "Prof Rao"
    # Somebody only talked about was not on the line.
    session.participants[0].role = ParticipationRole.MENTIONED
    assert resolve_owner(promise, analysis, session)[0] == "Someone else"


def test_deciding_again_starts_from_what_the_model_said() -> None:
    session, analysis = talk(PHONE)
    analysis.items = [item("I will submit the lab report tomorrow")]
    attribute(analysis, session)
    assert (analysis.items[0].owner, analysis.items[0].said_by) == ("Someone else", "Speaker 1")
    session.transcript = PHONE.replace("[Speaker 1]", "[You]")
    attribute(analysis, session)
    assert analysis.items[0].owner == "self"


# --- unnamed voices ------------------------------------------------------------


async def test_unnamed_voices_are_told_apart_and_not_kept(container) -> None:
    from tests.test_voice_and_account import _setup_voices, _span

    await _setup_voices(container, [1] * 3 + [5] * 3 + [6] * 3 + [5] * 3 + [7])
    voice = container.voice_service
    spans = [_span(0, 3, "a"), _span(3, 6, "b"), _span(6, 9, "c"), _span(9, 12, "d"), _span(12, 13, "e")]
    done = await voice.label_spans("dev-user", b"x", spans, conversation="s1")
    # The last is a second of a new voice: too little to call a person.
    assert [s.speaker for s in done] == ["self", "voice:1", "voice:2", "voice:1", "other"]

    voice.end_conversation("s1")
    assert "s1" not in voice._unnamed
    # After a restart numbering carries on; nobody inherits a number.
    again = await voice.label_spans("dev-user", b"x", [_span(3, 6, "b")], conversation="s1", voices_used=2)
    assert again[0].speaker == "voice:3"


# --- from the voice to the reminder --------------------------------------------


async def _phone_call(container, *, items=None):  # noqa: ANN202
    """A finished conversation: Speaker 1 promises, the user promises."""
    session = make_session("")
    session.user_id, session.owner_voice_known = "dev-user", True
    session.status = SessionStatus.READY
    said = [
        ("voice:1", "I will submit the lab report tomorrow."),
        ("self", "Okay, I will bring the slides tomorrow."),
        ("voice:1", "It is nearly done anyway."),
    ]
    spans = [
        TranscriptSpan(start_s=n * 4.0, end_s=n * 4.0 + 3, text=t, speaker=s)
        for n, (s, t) in enumerate(said)
    ]
    segment = Segment(
        id="g1", session_id=session.id, user_id="dev-user", seq=0, started_at=session.started_at,
        duration_s=12, mime_type="audio/wav", size_bytes=1, blob_key="gone",
        status=SegmentStatus.TRANSCRIBED, text=" ".join(t for _, t in said), spans=spans,
    )
    session.transcript = "\n".join(
        f"[{'You' if s == 'self' else 'Speaker 1'}] {t}" for s, t in said
    )
    due = DueDate(raw="tomorrow", date=dt.date.today() + dt.timedelta(days=1), resolution=DateResolution.CONFIDENT)
    analysis = ConversationAnalysis(
        id=session.id, session_id=session.id,
        items=[
            item(said[0][1]).model_copy(update={"due": due}),
            item(said[1][1], title="Bring the slides").model_copy(update={"due": due}),
        ],
    )
    attribute(analysis, session)
    await container.sessions_repo.put(session)
    await container.segments_repo.put(segment)
    await container.analyses_repo.put(analysis)
    await container.utterance_service.rebuild_for_session(session, [segment], analysis)
    await container.memory_service.write_from_analysis(session, analysis)
    tasks = await container.task_service.create_from_analysis(session, analysis)
    await container.action_engine.propose_from_analysis(session, analysis, tasks)
    return session


async def _tasks(client: AsyncClient) -> dict[str, dict]:
    return {t["title"]: t for t in (await client.get("/v1/tasks")).json()["tasks"]}


async def _pending(client: AsyncClient) -> dict[str, str]:
    body = (await client.get("/v1/actions/pending")).json()
    return {a["title"]: a["reason"] for a in body["actions"]}


async def test_the_professors_promise_is_kept_but_is_not_the_users(client, container) -> None:
    await _phone_call(container)
    tasks = await _tasks(client)
    theirs, mine = tasks["Submit the lab report"], tasks["Bring the slides"]
    assert (theirs["side"], theirs["owner"], theirs["said_by"]) == ("theirs", "Someone else", "Speaker 1")
    assert (mine["side"], mine["said_by"]) == ("mine", "You")
    assert await _pending(client) == {"Bring the slides": "You said you would do this."}
    # Kept in memory as theirs, and nobody called "Someone else" is invented.
    facts = [m.content for m in await container.memories_repo.list() if "lab report" in m.content]
    assert facts and facts[0].startswith("Someone else committed to")
    assert await container.people_repo.list() == []


async def test_naming_one_line_names_the_voice_and_moves_everything(client, container) -> None:
    session = await _phone_call(container)
    rao = await container.people_repo.put(Person(user_id="dev-user", canonical_name="Prof Rao"))
    line = min(await container.utterances_repo.list(session_id=session.id), key=lambda u: u.seq)
    done = (await client.post(f"/v1/utterances/{line.id}/speaker", json={"person_id": rao.id})).json()
    assert done["lines"] == 2 and done["utterance"]["speaker_name"] == "Prof Rao"
    task = (await _tasks(client))["Submit the lab report"]
    assert (task["owner"], task["side"]) == ("Prof Rao", "theirs")
    facts = [m.content for m in await container.memories_repo.list() if "lab report" in m.content]
    assert facts[0].startswith("Prof Rao committed to")
    stored = await container.sessions_repo.get(session.id)
    assert "[Prof Rao] It is nearly done anyway." in stored.transcript
    first = min(await container.utterances_repo.list(session_id=session.id), key=lambda u: u.seq)
    assert first.item_owner == "Prof Rao"
    await client.patch(f"/v1/tasks/{task['id']}", json={"owner": "Meera"})
    assert (await container.utterances_repo.get(first.id)).item_owner == "Meera"


async def test_saying_it_was_me_brings_the_task_and_its_reminder_back(client, container) -> None:
    session = await _phone_call(container)
    line = min(await container.utterances_repo.list(session_id=session.id), key=lambda u: u.seq)
    await client.post(f"/v1/utterances/{line.id}/speaker", json={"me": True})
    assert (await _tasks(client))["Submit the lab report"]["side"] == "mine"
    assert set(await _pending(client)) == {"Submit the lab report", "Bring the slides"}


async def test_what_the_user_settled_is_not_refiled(client, container) -> None:
    session = await _phone_call(container)
    task = (await _tasks(client))["Submit the lab report"]
    await client.patch(f"/v1/tasks/{task['id']}", json={"owner": "Meera"})
    line = min(await container.utterances_repo.list(session_id=session.id), key=lambda u: u.seq)
    await client.post(f"/v1/utterances/{line.id}/speaker", json={"me": True})
    assert (await _tasks(client))["Submit the lab report"]["owner"] == "Meera"
    assert "Submit the lab report" not in await _pending(client)


async def test_giving_a_task_away_withdraws_its_reminder(client, container) -> None:
    await container.people_repo.put(Person(user_id="dev-user", canonical_name="Arjun", is_self=True))
    await _phone_call(container)
    task = (await _tasks(client))["Bring the slides"]
    await client.patch(f"/v1/tasks/{task['id']}", json={"owner": "Meera"})
    assert await _pending(client) == {}
    left = await container.actions_repo.list(status=ActionStatus.REJECTED)
    assert left == []  # not recorded as the user refusing it


async def test_a_yes_to_is_it_yours_settles_the_task_too(client, container) -> None:
    said = "We need to hand in the forms by Wednesday."
    session, analysis = talk(f"[Speaker 1] {said}")
    session.user_id = "dev-user"
    due = DueDate(raw="Wednesday", date=dt.date.today() + dt.timedelta(days=2), resolution=DateResolution.CONFIDENT)
    analysis.items = [item(said, NEED, "group", "Hand in the forms").model_copy(update={"due": due})]
    tasks = await container.task_service.create_from_analysis(session, analysis)
    await container.action_engine.propose_from_analysis(session, analysis, tasks)
    assert (await _tasks(client))["Hand in the forms"]["side"] == "unattributed"
    [card] = (await client.get("/v1/actions/pending")).json()["actions"]
    assert card["reason"] == "Someone said this needs doing. Is it yours?"
    await client.post(f"/v1/actions/{card['id']}/approve")
    assert (await _tasks(client))["Hand in the forms"]["side"] == "mine"


async def test_the_same_words_from_two_people_are_two_promises(client, container) -> None:
    await _phone_call(container)
    session, analysis = talk("[You] I will submit the lab report.")
    session.user_id = "dev-user"
    analysis.items = [item("I will submit the lab report")]
    await container.task_service.create_from_analysis(session, analysis)
    sides = [t["side"] for t in (await client.get("/v1/tasks")).json()["tasks"] if "lab" in t["title"]]
    assert sorted(sides) == ["mine", "theirs"]


# --- teaching the voice --------------------------------------------------------


async def test_a_sample_must_sound_like_the_owner(client, container) -> None:
    from tests.test_voice_and_account import _setup_voices

    stub, _ = await _setup_voices(container, [3000] * 8)
    stub.embed = lambda audio, mime_type: _async(_onehot(int(audio.decode().split(":")[1])))
    ok = await client.post("/v1/voice/sample", files={"file": ("a.wav", b"voice:1", "audio/wav")}, data={"duration": "6"})
    assert ok.status_code == 200 and ok.json()["clip_count"] == 4 and ok.json()["quality"] == "strong"
    no = await client.post("/v1/voice/sample", files={"file": ("a.wav", b"voice:2", "audio/wav")}, data={"duration": "6"})
    assert no.status_code == 422 and "did not sound like you" in no.text


async def _async(value):  # noqa: ANN001, ANN202
    return value


async def test_enrolment_refuses_two_people_and_silence(client, container) -> None:
    stub = StubVoiceDriver([3000] * 8)
    container.voice_service._driver = stub

    def files(*who: int):  # noqa: ANN202
        return [("files", ("a.wav", f"voice:{k}".encode(), "audio/wav")) for k in who]

    mixed = await client.post("/v1/voice/enrol", files=files(1, 2, 3), data={"durations": "6,6,6"})
    assert mixed.status_code == 422 and "same person" in mixed.text
    stub.pattern = [0] * 8
    quiet = await client.post("/v1/voice/enrol", files=files(1, 1, 1), data={"durations": "6,6,6"})
    assert quiet.status_code == 422 and "too quiet" in quiet.text
