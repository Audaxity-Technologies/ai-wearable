"""A yes said out loud: what counts, what does not, and doing it once."""

from __future__ import annotations

import asyncio
import base64
import datetime as dt
import json
from contextlib import asynccontextmanager

import numpy as np
import pytest

from app.models.actions import Action, ActionStatus, ActionType, CarryState
from app.models.analysis import SpeechAct
from app.models.tasks import Task, TaskStatus
from app.models.users import User
from app.models.voice import SpeakerMatch, SpeakerVerdict
from app.services.consent import Said, was_read_out, what_they_said
from app.services.live_approvals import SpokenApprovals, say_time
from app.services.voice.watch import VoiceWatch

USER = User(id="dev-user", email="a@b.c", password_hash="x", display_name="A", tz="Asia/Kolkata")
READ = "Tomorrow, Friday 25 December at 2 in the afternoon: Call the dentist. Should I set it?"


# --- words ---------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "said"),
    [
        ("Yes.", Said.YES), ("Yeah, go ahead", Said.YES), ("Haan kar do", Said.YES),
        ("हाँ, कर दो।", Said.YES), ("ठीक है", Said.YES), ("जी हाँ लगा दीजिए", Said.YES),
        ("sure, thank you", Said.YES), ("Yes, call the dentist", Said.YES), ("Yes. <noise>", Said.YES),
        # The longer answers asked for when a voice was too short to know.
        ("Yes, please set that one", Said.YES), ("Yes, please set that reminder for me", Said.YES),
        ("Yes, I want you to set it", Said.YES), ("Yes, you can approve that one, thank you", Said.YES),
        ("yes, make it one", Said.UNCLEAR), ("yes, at one", Said.UNCLEAR), ("I can do it", Said.UNCLEAR),
        ("I will do it", Said.UNCLEAR), ("I would like that", Said.UNCLEAR),
        # Listening noises, laughter, somebody else's story.
        ("hmm", Said.UNCLEAR), ("acha", Said.UNCLEAR), ("right", Said.UNCLEAR), ("ha ha ha", Said.UNCLEAR),
        ("he said yes", Said.UNCLEAR), ("", Said.UNCLEAR), ("...", Said.UNCLEAR),
        # A yes with something in it.
        ("Yes, but make it six", Said.UNCLEAR), ("yes, at two", Said.UNCLEAR), ("haan 5 baje", Said.UNCLEAR),
        ("yes 2", Said.UNCLEAR), ("yes?", Said.UNCLEAR), ("Yes, I'll do it myself", Said.UNCLEAR),
        ("do it later", Said.UNCLEAR), ("yes wait", Said.UNCLEAR), ("not now", Said.UNCLEAR),
        ("yes, and also cancel the gym", Said.UNCLEAR), ("okay so what else is there", Said.UNCLEAR),
        # No is "not now"; dropping it takes saying so.
        ("No.", Said.NO), ("nahi", Said.NO), ("नहीं, रुको", Said.NO), ("no yes", Said.NO),
        ("remove it", Said.DROP), ("nahi chahiye, hata do", Said.DROP), ("हटा दो", Said.DROP),
        ("don't remove it", Said.UNCLEAR), ("should I remove it?", Said.UNCLEAR),
        ("wait, don't delete it", Said.UNCLEAR),
    ],
)
def test_what_an_answer_amounts_to(text: str, said: Said) -> None:
    assert what_they_said(text, READ) is said


@pytest.mark.parametrize(
    ("spoken", "read"),
    [
        ("Tomorrow, Friday the 25th, at 2 p.m., call the dentist. Shall I set it?", True),
        ("Kal do baje, dentist ko call karna hai. Set kar doon?", True),
        ("कल दोपहर दो बजे डेंटिस्ट को कॉल करना है, लगा दूँ?", True),
        ("Okay, shall I set it?", False),
        ("Tomorrow, call the dentist?", False),
        ("Tomorrow at three, call the dentist?", False),
        ("On Monday at two, call the dentist?", False),
        ("Tomorrow at two, pay the electrician?", False),
    ],
)
def test_whether_it_was_read_out(spoken: str, read: bool) -> None:
    found = was_read_out(
        spoken, title="Call the dentist", date=dt.date(2026, 12, 25), time=dt.time(14),
        today=dt.date(2026, 12, 24),
    )
    assert found is read


def test_the_hour_is_never_left_open() -> None:
    assert [say_time(dt.time(h)) for h in (0, 6, 12, 18, 22)] == [
        "12 in the morning", "6 in the morning", "12 in the afternoon", "6 in the evening", "10 at night",
    ]


# --- one talk, acted out -------------------------------------------------------


class Clock:
    now = 1000.0

    def __call__(self) -> float:
        return self.now


class Ears:
    """The voice watch, told what it hears."""

    def __init__(self) -> None:
        self.owner_recently, self.stranger, self.blind = True, False, False

    async def settle(self) -> None: ...

    def look_now(self) -> None: ...


class Room:
    def __init__(self, container, ears) -> None:  # noqa: ANN001
        self.clock, self.ears, self.screen, self.box = Clock(), ears, [], container
        self.spoken = SpokenApprovals(
            user=USER, approvals=container.approval_service, tasks=container.task_service,
            watch=ears, send=self._show, clock=self.clock,
        )

    async def _show(self, message: dict) -> None:
        self.screen.append(message)

    async def waits(self, title: str, *, hours: float = 26, type=ActionType.CALENDAR_EVENT, **more) -> Action:  # noqa: A002
        at = dt.datetime.now(dt.timezone(dt.timedelta(hours=5.5))) + dt.timedelta(hours=hours)
        payload = {"date": at.date().isoformat(), "time": at.strftime("%H:00"), "tz": USER.tz}
        payload.update(more.pop("payload", {}))
        return await self.box.actions_repo.put(
            Action(user_id=USER.id, type=type, title=title, reason="You said so.", payload=payload,
                   source_session_id="", source_quote="", **more)
        )

    def says(self, text: str, *, cut_at: float | None = None) -> None:
        """Audaxity speaks for four seconds, or is talked over part way."""
        self.spoken.model_said(text)
        self.spoken.model_audio(4.0)
        self.spoken.model_finished_making_it()
        self.clock.now += 4.0 * (cut_at or 1.0)
        self.spoken.interrupted() if cut_at else self.spoken.model_done()

    def hears(self, text: str) -> None:
        self.clock.now += 1
        self.spoken.user_said(text)

    async def read(self, *numbers: int, **more) -> dict:
        await self.spoken.waiting()
        out = await self.spoken.read_back({"numbers": list(numbers) or [1], "decision": "approve", **more})
        if "say_exactly" in out:
            self.says(out["say_exactly"])
        return out

    async def yes(self) -> dict:
        return await self.spoken.answer({"meant": "yes"})


@pytest.fixture
def room(container, monkeypatch):  # noqa: ANN001, ANN201
    monkeypatch.setattr("app.services.live_approvals.WORDS_LATE_SECONDS", 0.05)
    return Room(container, Ears())


async def _now(room: Room, action: Action) -> Action:
    return await room.box.actions_repo.get(action.id)


async def test_a_plain_yes_after_a_full_read_back_sets_it(room) -> None:
    # The date is given: 26 hours from now is not "tomorrow" after 10 pm.
    now = dt.datetime.now(dt.timezone(dt.timedelta(hours=5.5)))
    action = await room.waits(
        "Call the dentist", payload={"date": (now.date() + dt.timedelta(days=1)).isoformat()}
    )
    asked = await room.read()
    assert "Call the dentist" in asked["say_exactly"] and "tomorrow" in asked["say_exactly"].lower()
    room.hears("Haan, kar do.")
    assert "Approved" in (await room.yes())["result"]
    done = await _now(room, action)
    assert (done.status, done.carry) == (ActionStatus.EXECUTED, CarryState.WAITING)
    assert any(e.event == "approved" and "Haan, kar do" in e.detail for e in done.history)
    assert [m["type"] for m in room.screen] == ["offer", "decided"]
    assert room.screen[-1]["actions"][0]["id"] == action.id


@pytest.mark.parametrize("why", ["silence", "unread", "cut", "old", "said before", "hmm", "a change"])
async def test_nothing_happens_without_all_of_it(room, why: str) -> None:
    action = await room.waits("Call the dentist")
    if why == "unread":
        await room.spoken.waiting()
        await room.spoken.read_back({"numbers": [1], "decision": "approve"})
        room.says("Shall I go ahead with the first one?")
        room.hears("Yes")
    elif why == "cut":
        await room.spoken.waiting()
        out = await room.spoken.read_back({"numbers": [1], "decision": "approve"})
        room.says(out["say_exactly"], cut_at=0.4)
        room.hears("Yes yes")
    elif why == "said before":
        await room.spoken.waiting()
        room.hears("Yes, the first one")
        await room.read()
    else:
        await room.read()
        if why == "old":
            room.hears("Yes")
            room.clock.now += 61
        elif why == "hmm":
            room.hears("Hmm, acha")
        elif why == "a change":
            room.hears("Yes, but make it six")
    answer = await room.yes()
    assert "Nothing was done" in answer["error"]
    assert (await _now(room, action)).status is ActionStatus.PROPOSED


async def test_answering_on_the_last_word_is_an_answer(room) -> None:
    await room.waits("Call the dentist")
    await room.spoken.waiting()
    out = await room.spoken.read_back({"numbers": [1], "decision": "approve"})
    room.says(out["say_exactly"], cut_at=0.95)
    room.hears("Yes")
    assert "result" in await room.yes()


async def test_all_made_but_cut_off_while_playing_is_not_read(room) -> None:
    """The model finishes long before the speaker does."""
    action = await room.waits("Call the dentist")
    await room.spoken.waiting()
    out = await room.spoken.read_back({"numbers": [1], "decision": "approve"})
    room.spoken.model_said(out["say_exactly"])
    room.spoken.model_audio(6.0)
    room.spoken.model_done()
    room.clock.now += 1
    room.spoken.interrupted()
    room.hears("Yes")
    assert "error" in await room.yes()
    assert (await _now(room, action)).status is ActionStatus.PROPOSED


async def test_words_that_arrive_after_the_model_acted_still_count(room, monkeypatch) -> None:
    monkeypatch.setattr("app.services.live_approvals.WORDS_LATE_SECONDS", 2)
    await room.waits("Call the dentist")
    await room.read()
    answering = asyncio.create_task(room.yes())
    await asyncio.sleep(0.05)
    room.hears("Yes")
    await asyncio.sleep(0.05)
    room.hears(", please")
    assert "result" in await answering


async def test_a_change_of_mind_a_moment_later_is_heard(room, monkeypatch) -> None:
    monkeypatch.setattr("app.services.live_approvals.WORDS_LATE_SECONDS", 2)
    action = await room.waits("Call the dentist")
    await room.read()
    answering = asyncio.create_task(room.yes())
    await asyncio.sleep(0.05)
    room.hears("Yes")
    await asyncio.sleep(0.05)
    room.hears(" no wait")
    assert "error" in await answering
    assert (await _now(room, action)).status is ActionStatus.PROPOSED


@pytest.mark.parametrize("ears", ["other", "unsure", "no voiceprint", "not set up"])
async def test_somebody_elses_yes_is_not_the_users(room, ears: str) -> None:
    action = await room.waits("Call the dentist")
    if ears == "not set up":
        room.spoken._watch = None  # noqa: SLF001
    else:
        room.ears.owner_recently, room.ears.stranger = False, ears == "other"
        room.ears.blind = ears == "no voiceprint"
    await room.read()
    room.hears("Yes")
    if ears == "unsure":  # Asked once for a longer answer, and then no more.
        assert "full sentence" in (await room.yes())["say_exactly"]
        assert (await _now(room, action)).status is ActionStatus.PROPOSED
        room.hears("Yes, please set that one")
    assert "tap" in (await room.yes())["error"]
    assert (await _now(room, action)).status is ActionStatus.PROPOSED
    assert room.screen[-1]["state"] == "tap"
    # The card does it, once.
    offer = room.screen[-1]["offer"]
    assert "Approved" in await room.spoken.tapped(offer, True)
    assert await room.spoken.tapped(offer, True) is None
    done = await _now(room, action)
    assert done.status is ActionStatus.EXECUTED
    assert [e.event for e in done.history].count("executed") == 1


async def test_a_longer_yes_is_known_by_its_voice(room) -> None:
    action = await room.waits("Call the dentist")
    room.ears.owner_recently = False
    await room.read()
    room.hears("Yes")
    room.says((await room.yes())["say_exactly"])
    # Not the same yes over again, and not silence.
    room.ears.owner_recently = True
    assert "error" in await room.yes()
    assert (await _now(room, action)).status is ActionStatus.PROPOSED
    await room.read()
    room.hears("Yes, please set that one")
    assert "Approved" in (await room.yes())["result"]


async def test_a_tap_on_no_or_on_an_old_card_does_nothing(room) -> None:
    action = await room.waits("Call the dentist")
    await room.read()
    assert await room.spoken.tapped("something else", True) is None
    assert "left waiting" in await room.spoken.tapped(room.screen[-1]["offer"], False)
    assert (await _now(room, action)).status is ActionStatus.PROPOSED


async def test_one_yes_is_used_once(room) -> None:
    first, second = await room.waits("Call the dentist"), await room.waits("Pay the plumber")
    await room.read(1)
    room.hears("Yes")
    results = await asyncio.gather(room.yes(), room.yes())
    assert sum("result" in r for r in results) == 1
    states = [(await _now(room, a)).status for a in (first, second)]
    assert sorted(states) == [ActionStatus.EXECUTED, ActionStatus.PROPOSED]


async def test_it_changed_on_another_screen_meanwhile(room) -> None:
    action = await room.waits("Call the dentist")
    await room.read()
    await room.box.approval_service.edit(action.id, time=dt.time(20), user_id=USER.id)
    room.hears("Yes")
    answer = await room.yes()
    assert "changed while you were talking" in answer["error"] and "result" not in answer
    assert (await _now(room, action)).status is ActionStatus.PROPOSED


async def test_a_change_is_read_back_and_made_only_on_yes(room) -> None:
    action = await room.waits("Call the dentist")
    out = await room.read(1, new_time="18:00")
    assert "6 in the evening" in out["say_exactly"]
    assert (await _now(room, action)).payload == action.payload
    room.hears("Yes")
    assert "result" in await room.yes()
    done = await _now(room, action)
    assert done.payload["time"] == "18:00" and done.status is ActionStatus.EXECUTED


async def test_when_it_may_be_somebody_elses_the_question_says_so(room) -> None:
    action = await room.waits("Hand in the forms")
    action.reason = "Someone said this needs doing. Is it yours?"
    await room.box.actions_repo.put(action)
    out = await room.read()
    assert out["say_exactly"].endswith("Hand in the forms. Is it yours, and should I set it?")
    room.hears("Yes")
    assert "Approved" in (await room.yes())["result"]


async def test_no_and_later_leave_it_waiting(room) -> None:
    action = await room.waits("Call the dentist")
    for meant in ("no", "later"):
        await room.read()
        assert "Nothing was changed" in (await room.spoken.answer({"meant": meant}))["result"]
        assert (await _now(room, action)).status is ActionStatus.PROPOSED


async def test_removing_takes_its_own_yes(room) -> None:
    action = await room.waits("Call the dentist")
    await room.read()
    room.hears("Remove it")
    assert "decision remove" in (await room.yes())["error"]
    out = await room.spoken.read_back({"numbers": [1], "decision": "remove"})
    room.says(out["say_exactly"])
    room.hears("Yes, remove it")
    assert "Removed" in (await room.yes())["result"]
    assert (await _now(room, action)).status is ActionStatus.REJECTED


async def test_yes_to_all_is_the_three_that_were_read(room) -> None:
    for title in ("Call the dentist", "Pay the plumber", "Book the hall", "Email the caterer"):
        await room.waits(title)
    await room.spoken.waiting()
    assert "At most 3" in (await room.spoken.read_back({"numbers": [1, 2, 3, 4], "decision": "approve"}))["error"]
    await room.read(1, 2, 3)
    room.hears("Haan, sab kar do")
    assert "result" in await room.yes()
    left = await room.box.approval_service.list_pending(user_id=USER.id)
    assert [a.title for a in left] == ["Call the dentist"]  # Newest are listed first.


async def test_leaving_one_of_several_out_of_the_reading_leaves_all(room) -> None:
    await room.waits("Call the dentist")
    await room.waits("Pay the plumber")
    await room.spoken.waiting()
    out = await room.spoken.read_back({"numbers": [1, 2], "decision": "approve"})
    room.says(out["say_exactly"].split(". ")[0] + ". Should I set both?")
    room.hears("Yes")
    assert "error" in await room.yes()
    assert len(await room.box.approval_service.list_pending(user_id=USER.id)) == 2


async def test_what_cannot_be_set_by_voice(room) -> None:
    await room.waits("Tell Ravi the plan", type=ActionType.MESSAGE, payload={"to": "Ravi", "message": "Hi"})
    assert "only they can send it" in (await room.read(1))["error"]
    room.box.actions_repo  # noqa: B018
    await room.waits("Submit the form", needs_clarification=True)
    assert "not clear" in (await room.read(1))["error"]
    await room.waits("Catch the train", hours=-3)
    assert "has passed" in (await room.read(1))["error"]
    assert "no number 9" in (await room.read(9))["error"]
    assert "HH:MM" in (await room.read(1, new_time="six"))["error"]


async def test_a_task_is_marked_done_the_same_way(room) -> None:
    task = await room.box.tasks_repo.put(
        Task(user_id=USER.id, title="Call the dentist", owner="self", act=SpeechAct.COMMITMENT,
             source_session_ids=[], source_quotes=[])
    )
    out = await room.spoken.offer_done(task)
    room.says(out["say_exactly"])
    room.hears("Yes")
    assert "Marked as done" in (await room.yes())["result"]
    assert (await room.box.tasks_repo.get(task.id)).status is TaskStatus.DONE


# --- the phone's half ----------------------------------------------------------


async def test_the_phone_takes_it_once_and_says_how_it_went(room, client) -> None:
    action = await room.waits("Call the dentist")
    await room.read()
    room.hears("Yes")
    await room.yes()
    listed = (await client.get("/v1/actions/to-carry-out")).json()["actions"]
    assert [(a["id"], a["carry"]) for a in listed] == [(action.id, "waiting")]
    claims = await asyncio.gather(*(client.post(f"/v1/actions/{action.id}/claim", json={}) for _ in range(3)))
    assert sorted(c.json()["yours"] for c in claims) == [False, False, True]
    # Taken and never heard of again: the user is asked, nothing is repeated.
    assert (await client.get("/v1/actions/to-carry-out")).json()["actions"][0]["carry"] == "claimed"
    assert (await client.post(f"/v1/actions/{action.id}/claim", json={"again": True})).json()["yours"]
    await client.post(f"/v1/actions/{action.id}/carried", json={"result": "Alarm set."})
    assert (await client.get("/v1/actions/to-carry-out")).json()["actions"] == []
    assert not (await client.post(f"/v1/actions/{action.id}/claim", json={"again": True})).json()["yours"]


async def test_a_tap_in_approvals_leaves_nothing_to_carry_out(room, client) -> None:
    action = await room.waits("Call the dentist")
    await client.post(f"/v1/actions/{action.id}/approve")
    assert (await client.get("/v1/actions/to-carry-out")).json()["actions"] == []


# --- whose voice ---------------------------------------------------------------


def _speech(seconds: float, loud: int = 3000) -> list[bytes]:
    frame = (np.sin(np.arange(1600) / 5) * loud).astype("<i2").tobytes()
    return [frame] * round(seconds * 10)


SILENCE = [b"\x00" * 3200] * 7


class Judge:
    def __init__(self, *verdicts: SpeakerVerdict, trustworthy: bool = True) -> None:
        self.verdicts, self.trustworthy, self.lengths = list(verdicts), trustworthy, []

    async def verify(self, user_id: str, audio: bytes, *, mime_type: str) -> SpeakerMatch:
        self.lengths.append((len(audio) - 44) / 32000)
        return SpeakerMatch(verdict=self.verdicts.pop(0), trustworthy=self.trustworthy)


async def _listen(judge: Judge, *parts: tuple[list[bytes], bool]) -> tuple[VoiceWatch, Clock]:
    clock = Clock()
    watch = VoiceWatch(voice=judge, user_id="u", clock=clock)
    for frames, playing in parts:
        for frame in frames:
            clock.now += 0.1
            watch.hear(frame, playing=playing)
        await asyncio.sleep(0)
        await watch.settle()
    return watch, clock


OWNER, OTHER, UNSURE = SpeakerVerdict.OWNER, SpeakerVerdict.OTHER, SpeakerVerdict.UNCERTAIN


async def test_the_owner_counts_for_a_minute(container) -> None:
    watch, clock = await _listen(Judge(OWNER), (_speech(2) + SILENCE, False))
    assert watch.owner_recently and not watch.stranger
    clock.now += 61
    assert not watch.owner_recently


async def test_somebody_else_speaking_last_undoes_it() -> None:
    watch, _ = await _listen(Judge(OWNER, OTHER), (_speech(2) + SILENCE, False), (_speech(0.8) + SILENCE, False))
    assert watch.stranger and not watch.owner_recently


async def test_a_short_word_can_count_against_but_not_for() -> None:
    watch, _ = await _listen(Judge(OWNER), (_speech(0.8) + SILENCE, False))
    assert not watch.owner_recently and not watch.stranger


async def test_the_quiet_inside_a_word_counts_and_a_pause_does_not() -> None:
    judge = Judge(OWNER, OWNER)
    word, gap = _speech(0.5), [b"\x00" * 3200] * 2
    watch, _ = await _listen(judge, (word + gap + word + SILENCE, False))
    assert watch.owner_recently and judge.lengths == [pytest.approx(1.2)]
    await _listen(judge, (word + [b"\x00" * 3200] * 5 + word + SILENCE, False))
    assert judge.lengths[-1] == pytest.approx(1.3)  # Cut to 0.3, not kept whole.


async def test_our_own_voice_and_an_empty_room_are_not_checked() -> None:
    judge = Judge()
    watch, _ = await _listen(judge, (_speech(3), True), (_speech(3, loud=60) + SILENCE, False))
    assert judge.lengths == [] and not watch.stranger


async def test_a_model_that_cannot_be_trusted_says_nothing() -> None:
    watch, _ = await _listen(Judge(OWNER, trustworthy=False), (_speech(2) + SILENCE, False))
    assert not watch.owner_recently


async def test_only_the_end_of_a_long_speech_is_checked() -> None:
    judge = Judge(OWNER)
    await _listen(judge, (_speech(20) + SILENCE, False))
    assert max(judge.lengths) <= 5.0


# --- through the whole relay ---------------------------------------------------


class Model:
    """Speaks Gemini's protocol and answers what it is sent."""

    def __init__(self, script) -> None:  # noqa: ANN001
        self.sent: list[dict] = []
        self._script, self._out = script, asyncio.Queue()

    async def send(self, raw: str) -> None:
        message = json.loads(raw)
        self.sent.append(message)
        if "realtimeInput" not in message:
            for reply in self._script(message) or []:
                self._out.put_nowait(reply)

    async def recv(self) -> str:
        return json.dumps({"setupComplete": {}})

    async def __aiter__(self):  # noqa: ANN204
        while True:
            yield json.dumps(await self._out.get())


def _call(name: str, **args) -> dict:  # noqa: ANN003
    return {"toolCall": {"functionCalls": [{"id": name, "name": name, "args": args}]}}


def _content(**content) -> dict:  # noqa: ANN003
    return {"serverContent": content}


def _speaks(text: str) -> list[dict]:
    pcm = base64.b64encode(b"\x00\x00" * 2400).decode()
    return [
        _content(outputTranscription={"text": text}),
        _content(modelTurn={"parts": [{"inlineData": {"data": pcm}}]}),
        _content(generationComplete=True),
        _content(turnComplete=True),
    ]


async def _go_through(container, tap: bool | None = None, **how):  # noqa: ANN001, ANN003, ANN202
    """Opens on Approvals, hears the first item, answers yes, and leaves."""
    phone: list[dict] = []
    left = asyncio.Event()

    def script(message: dict) -> list[dict]:
        if "clientContent" in message:
            text = message["clientContent"]["turns"][0]["parts"][0]["text"]
            return [_call("list_waiting")] if "opened this" in text else _speaks("Done.")
        for reply in message.get("toolResponse", {}).get("functionResponses", []):
            if reply["name"] == "list_waiting":
                return [_call("read_back", numbers=[1], decision="approve")]
            if reply["name"] == "read_back":
                # The words come after the call that depends on them.
                return [
                    *_speaks(reply["response"]["say_exactly"]),
                    _call("their_answer", meant="yes"),
                    _content(inputTranscription={"text": " Yes, do it"}),
                ]
        return []

    model = Model(script)

    @asynccontextmanager
    async def connect():  # noqa: ANN202
        yield model

    taps: list[str] = []

    async def receive():  # noqa: ANN202
        await asyncio.sleep(0.01)
        if taps:
            return taps.pop()
        return None if left.is_set() else b"\x00" * 320

    async def send(message) -> None:  # noqa: ANN001
        if not isinstance(message, dict):
            return
        phone.append(message)
        if message["type"] == "offer" and message["state"] == "tap" and tap is not None:
            taps.append(json.dumps({"type": "tap", "offer": message["offer"], "yes": tap}))
        elif message["type"] == "decided" or (message["type"] == "offer" and message["state"] == "gone"):
            left.set()

    async with asyncio.timeout(20):
        await container.live_service.converse(
            USER, receive, send, connect=connect, may_decide=True, go_through=True, **how
        )
    return model, phone


async def test_going_through_approvals_from_start_to_set(container, monkeypatch) -> None:
    async def enrolled(self, user_id: str) -> bool:  # noqa: ANN001
        return True

    monkeypatch.setattr(type(container.voice_service), "knows_owner", enrolled)
    monkeypatch.setattr(VoiceWatch, "owner_recently", property(lambda self: True))
    room = Room(container, Ears())
    action = await room.waits("Call the dentist")
    model, phone = await _go_through(container)
    assert (await _now(room, action)).status is ActionStatus.EXECUTED
    assert [m for m in phone if m["type"] == "decided"][0]["done"] == ["Call the dentist"]
    offered = {t["name"] for t in model.sent[0]["setup"]["tools"][0]["functionDeclarations"]}
    assert {"read_back", "their_answer", "search_memory"} <= offered


@pytest.mark.parametrize("tap", [True, False])
async def test_with_no_voice_set_up_the_last_step_is_a_tap(container, tap: bool) -> None:
    room = Room(container, Ears())
    action = await room.waits("Call the dentist")
    await _go_through(container, tap=tap)
    expected = ActionStatus.EXECUTED if tap else ActionStatus.PROPOSED
    assert (await _now(room, action)).status is expected


def test_an_app_that_cannot_carry_it_out_is_not_offered_it(container) -> None:
    offered = container.live_service.setup(USER)["setup"]
    names = {t["name"] for t in offered["tools"][0]["functionDeclarations"]}
    assert names == {"search_memory", "list_open_tasks", "propose_reminder"}
    assert "{doing}" not in json.dumps(offered)


async def test_a_strange_voice_hears_nothing_private_until_the_owner_confirms(container) -> None:
    from app.services.live import LiveTools

    shut = True

    async def shut_out() -> bool:
        return shut

    tools = LiveTools(
        user=USER, retrieval=container.retrieval_service, tasks=container.tasks_repo,
        actions=container.actions_repo, shut_out=shut_out,
    )
    for name in ("search_memory", "list_open_tasks", "list_waiting"):
        assert "not the owner's voice" in (await tools.call(name, {"question": "x"}))[0]["error"]
    shut = False
    assert "result" in (await tools.call("list_open_tasks", {}))[0]
