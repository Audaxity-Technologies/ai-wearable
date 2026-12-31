"""Who said each line (voice), and the features matched against Neo 1:
asking about one conversation, important tasks, export and erase.

Voice logic is tested with a stub driver whose "audio" says outright which
speaker is talking each second, so every branch of the labelling rules is
exercised without a model. The real ONNX model has its own smoke test,
skipped when the model file is not present.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from pathlib import Path

import numpy as np
import pytest
from httpx import AsyncClient

from app.container import Container
from app.core.time_utils import utc_now
from app.models.analysis import (
    OWNER_SELF,
    OWNER_UNKNOWN,
    AnalysisItem,
    ConversationAnalysis,
    Participant,
    SpeechAct,
)
from app.models.domain import TranscriptSpan
from app.models.people import Person
from app.models.voice import VoiceProfile
from app.services.attribution import OwnerEvidence, resolve_owner
from app.services.transcription.gemini_driver import GeminiTranscriptionDriver
from app.services.voice.speakers import speaker_of, tagged_lines
from tests.test_analysis import make_session

RATE = 16_000
DIM = 8


def _onehot(k: int) -> list[float]:
    v = [0.01] * DIM
    v[k] = 1.0
    n = sum(x * x for x in v) ** 0.5
    return [x / n for x in v]


class StubVoiceDriver:
    """Each second of "audio" is a speaker number. Enrolment audio is the
    bytes b"spk:N"; segment audio is ignored and `pattern` is used."""

    trustworthy = True
    model_id = "stub-voice"
    owner_threshold = 0.55
    other_threshold = 0.35

    def __init__(self, pattern: list[int]) -> None:
        self.pattern = pattern

    async def readiness(self) -> tuple[bool, str]:
        return True, "stub"

    async def embed(self, audio: bytes, *, mime_type: str) -> list[float]:
        return _onehot(int(audio.decode().split(":")[1]))

    async def decode(self, audio: bytes) -> np.ndarray:
        return np.repeat(np.array(self.pattern, dtype=np.float32), RATE)

    async def embed_many(self, clips: list[np.ndarray]) -> list[list[float] | None]:
        out: list[list[float] | None] = []
        for clip in clips:
            if clip.size < RATE:
                out.append(None)
                continue
            speakers, counts = np.unique(clip.astype(int), return_counts=True)
            mixed = np.zeros(DIM)
            for k, c in zip(speakers, counts, strict=True):
                mixed += np.array(_onehot(int(k))) * c
            out.append((mixed / np.linalg.norm(mixed)).tolist())
        return out


async def _setup_voices(container: Container, pattern: list[int]) -> tuple[StubVoiceDriver, str]:
    stub = StubVoiceDriver(pattern)
    container.voice_service._driver = stub  # noqa: SLF001 - test seam
    await container.voice_profiles_repo.put(
        VoiceProfile(
            id="dev-user", user_id="dev-user", centroid=_onehot(1), dim=DIM,
            model_id=stub.model_id, clip_count=3, total_seconds=18,
        )
    )
    pulkit = Person(user_id="dev-user", canonical_name="Pulkit")
    await container.people_repo.put(pulkit)
    await container.voice_profiles_repo.put(
        VoiceProfile(
            id=f"person:dev-user:{pulkit.id}", user_id="dev-user", person_id=pulkit.id,
            centroid=_onehot(2), dim=DIM, model_id=stub.model_id, clip_count=1,
        )
    )
    return stub, pulkit.id


def _span(start: float, end: float, text: str) -> TranscriptSpan:
    return TranscriptSpan(start_s=start, end_s=end, text=text)


# --- labelling -----------------------------------------------------------------


async def test_each_line_is_labelled_by_voice(container: Container) -> None:
    # seconds: 0-1 you, 2-3 Pulkit, 4-5 a stranger, 6 you (too short), 7-8 mixed
    _, pulkit = await _setup_voices(container, [1, 1, 2, 2, 3, 3, 1, 1, 2])
    spans = [
        _span(0, 2, "I'll send the deck."),
        _span(2, 4, "I will book the venue."),
        _span(4, 6, "Sounds good."),
        _span(6, 6.5, "Yes."),
        _span(7, 9, "Both at once."),
    ]
    out = await container.voice_service.label_spans("dev-user", b"audio", spans)
    assert [s.speaker for s in out] == ["self", pulkit, "other", None, None]


async def test_no_labels_from_an_untrusted_driver(container: Container) -> None:
    spans = [_span(0, 2, "I'll send the deck.")]
    out = await container.voice_service.label_spans("dev-user", b"audio", spans)
    assert out[0].speaker is None  # the fake driver may never name a speaker


async def test_no_labels_when_nobody_is_enrolled(container: Container) -> None:
    container.voice_service._driver = StubVoiceDriver([1, 1])  # noqa: SLF001
    out = await container.voice_service.label_spans(
        "dev-user", b"audio", [_span(0, 2, "Hello there.")]
    )
    assert out[0].speaker is None


async def test_learning_a_person_creates_then_refines_their_voiceprint(
    container: Container,
) -> None:
    container.voice_service._driver = StubVoiceDriver([4, 4, 4, 4])  # noqa: SLF001
    first = await container.voice_service.learn("dev-user", b"a", 0, 2, person_id="p1")
    assert first.person_id == "p1" and first.clip_count == 1
    again = await container.voice_service.learn("dev-user", b"a", 2, 4, person_id="p1")
    assert again.clip_count == 2
    assert await container.voice_service.known_voices("dev-user") == {"p1"}
    await container.voice_service.forget_person("dev-user", "p1")
    assert await container.voice_service.known_voices("dev-user") == set()


# --- tags in the transcript and owners -----------------------------------------


def test_tagged_lines_group_one_voice_and_leave_unknowns_plain() -> None:
    spans = [
        TranscriptSpan(start_s=0, end_s=1, text="Hi.", speaker="self"),
        TranscriptSpan(start_s=1, end_s=2, text="I'll send it.", speaker="self"),
        TranscriptSpan(start_s=2, end_s=3, text="Great.", speaker="p1"),
        TranscriptSpan(start_s=3, end_s=4, text="Hmm.", speaker=None),
    ]
    lines = tagged_lines(spans, {"p1": "Pulkit"}.get)
    assert lines == ["[You] Hi. I'll send it.", "[Pulkit] Great.", "Hmm."]


def test_speaker_of_reads_the_tag_on_the_quoted_line() -> None:
    transcript = "[You] I'll send the deck tonight.\n[Pulkit] I will book the venue."
    assert speaker_of(transcript, "I will book the venue") == "Pulkit"
    assert speaker_of(transcript, "send the deck tonight") == "You"
    assert speaker_of("I will book the venue.", "book the venue") is None


def _item(quote: str) -> AnalysisItem:
    return AnalysisItem(
        title="Book the venue", act=SpeechAct.COMMITMENT, owner=OWNER_SELF,
        source_quote=quote, confidence=0.9,
    )


def _two_people(transcript: str):  # noqa: ANN202
    session = make_session(transcript)
    analysis = ConversationAnalysis(
        id=session.id, session_id=session.id,
        participants=[Participant(name="Pulkit", speaking=True)],
    )
    return session, analysis


def test_a_promise_is_credited_to_the_voice_that_made_it() -> None:
    session, analysis = _two_people(
        "[You] I'll send the deck tonight.\n[Pulkit] I will book the venue."
    )
    assert resolve_owner(_item("I will book the venue"), analysis, session)[:2] == (
        "Pulkit", OwnerEvidence.VOICE,
    )
    assert resolve_owner(_item("I'll send the deck tonight"), analysis, session)[:2] == (
        OWNER_SELF, OwnerEvidence.VOICE,
    )


def test_a_stranger_voice_rules_the_user_out() -> None:
    """Their promise, kept as theirs, with a name to offer for who it was."""
    session, analysis = _two_people("[Someone else] I will book the venue.")
    owner, evidence, candidates = resolve_owner(
        _item("I will book the venue"), analysis, session, user_name="Manan"
    )
    assert owner == "Someone else" and evidence is OwnerEvidence.OTHER_VOICE
    assert not evidence.is_attributed and candidates == ["Pulkit"]


def test_without_tags_the_old_rules_still_apply() -> None:
    session, analysis = _two_people("I will book the venue.")
    _, evidence, candidates = resolve_owner(
        _item("I will book the venue"), analysis, session, user_name="Manan"
    )
    assert evidence is OwnerEvidence.UNRESOLVED_SPEAKER
    assert candidates == ["Manan", "Pulkit"]


async def test_a_recorded_conversation_is_tagged_by_voice(
    client: AsyncClient, container: Container, wav_bytes: bytes
) -> None:
    # The fake transcriber gives 5-second lines; you speak 0-5, Pulkit 5-10.
    await _setup_voices(container, [1] * 5 + [2] * 5 + [3] * 40)
    opened = await client.post("/v1/sessions", json={"tz": "Asia/Kolkata"})
    session_id = opened.json()["id"]
    await client.post(
        "/v1/ingest/audio",
        data={
            "segment_id": str(uuid.uuid4()), "session_id": session_id, "seq": "0",
            "started_at": utc_now().isoformat(), "duration_s": "30",
        },
        files={"file": ("a.wav", wav_bytes, "audio/wav")},
    )
    await container.pipeline.drain()
    await client.post(f"/v1/sessions/{session_id}/close")
    await container.pipeline.drain()
    session = await container.sessions_repo.get(session_id)
    lines = (session.transcript or "").splitlines()
    assert lines[0].startswith("[You] ")
    assert lines[1].startswith("[Pulkit] ")

    rows = (await client.get(f"/v1/utterances/by-session/{session_id}")).json()
    names = [u["speaker_name"] for u in rows["utterances"]]
    assert names[:2] == ["You", "Pulkit"]


async def test_saying_who_spoke_a_line_learns_their_voice(
    client: AsyncClient, container: Container, wav_bytes: bytes
) -> None:
    container.voice_service._driver = StubVoiceDriver([5] * 60)  # noqa: SLF001
    asha = Person(user_id="dev-user", canonical_name="Asha")
    await container.people_repo.put(asha)
    opened = await client.post("/v1/sessions", json={"tz": "Asia/Kolkata"})
    session_id = opened.json()["id"]
    await client.post(
        "/v1/ingest/audio",
        data={
            "segment_id": str(uuid.uuid4()), "session_id": session_id, "seq": "0",
            "started_at": utc_now().isoformat(), "duration_s": "30",
        },
        files={"file": ("a.wav", wav_bytes, "audio/wav")},
    )
    await container.pipeline.drain()
    await client.post(f"/v1/sessions/{session_id}/close")
    await container.pipeline.drain()
    rows = (await client.get(f"/v1/utterances/by-session/{session_id}")).json()
    line = rows["utterances"][0]

    response = await client.post(
        f"/v1/utterances/{line['id']}/speaker", json={"person_id": asha.id}
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["learned"] is True
    assert body["utterance"]["speaker_name"] == "Asha"
    assert await container.voice_service.known_voices("dev-user") == {asha.id}
    bad = await client.post(f"/v1/utterances/{line['id']}/speaker", json={})
    assert bad.status_code == 422


# --- the real model --------------------------------------------------------------

MODEL = Path(__file__).resolve().parent.parent / "models/voice/wespeaker_resnet34_lm.onnx"


@pytest.mark.skipif(not MODEL.is_file(), reason="voice model not downloaded")
async def test_the_real_model_embeds_a_wav(wav_bytes: bytes) -> None:
    pytest.importorskip("onnxruntime")
    pytest.importorskip("av")
    from app.services.voice.audio import decode, fbank
    from app.services.voice.onnx_driver import OnnxSpeakerEmbeddingDriver

    samples = decode(wav_bytes)
    assert samples.size == RATE  # one second, 16 kHz mono
    tone = (3000 * np.sin(np.arange(3 * RATE) * 2 * np.pi * 180 / RATE)).astype(np.float32)
    assert fbank(tone).shape == (298, 80)
    driver = OnnxSpeakerEmbeddingDriver(MODEL)
    vector = driver.embed_samples(tone)
    assert len(vector) == 256
    assert abs(sum(v * v for v in vector) - 1) < 1e-6
    (short,) = await driver.embed_many([tone[:8000]])
    assert short is None  # half a second is not enough to judge a voice


def test_a_forgotten_recording_never_reaches_the_model_whole() -> None:
    """Its memory grows with length, and the hosted server has 512 MB."""
    from app.services.voice.onnx_driver import MAX_PIECES, OnnxSpeakerEmbeddingDriver

    heard: list[int] = []

    class Session:
        def run(self, _: object, feeds: dict) -> tuple:
            heard.append(feeds["feats"].shape[1])
            return (np.ones((1, 256), dtype=np.float32),)

    driver = OnnxSpeakerEmbeddingDriver(MODEL)
    driver._session = Session()
    vector = driver.embed_samples(np.ones(5 * 60 * RATE, dtype=np.float32))
    assert len(heard) == MAX_PIECES
    assert max(heard) <= 1200  # 12 seconds of 10 ms frames
    assert abs(sum(v * v for v in vector) - 1) < 1e-6
    heard.clear()
    driver.embed_samples(np.ones(8 * RATE, dtype=np.float32))
    assert len(heard) == 1  # an ordinary clip is heard as it always was


def test_gemini_splits_a_span_at_a_pause() -> None:
    driver = GeminiTranscriptionDriver(api_key="k")
    words = [("I'll", 0.0, 0.3), ("send", 0.3, 0.6), ("Okay", 2.0, 2.3), ("thanks", 2.3, 2.6)]
    payload = {"steps": [{"content": [{"text": "I'll send Okay thanks", "annotations": [
        {"type": "word_info", "text": w, "start_offset": f"{a}s", "end_offset": f"{b}s",
         "language_code": "en"} for w, a, b in words
    ]}]}]}
    result = driver._parse(payload)  # noqa: SLF001
    assert [s.text for s in result.spans] == ["I'll send", "Okay thanks"]


# --- ask about one conversation ----------------------------------------------------


async def test_asking_about_one_conversation_uses_its_transcript(
    client: AsyncClient, container: Container, wav_bytes: bytes, llm
) -> None:
    opened = await client.post("/v1/sessions", json={"tz": "Asia/Kolkata"})
    session_id = opened.json()["id"]
    await client.post(
        "/v1/ingest/audio",
        data={
            "segment_id": str(uuid.uuid4()), "session_id": session_id, "seq": "0",
            "started_at": utc_now().isoformat(), "duration_s": "30",
        },
        files={"file": ("a.wav", wav_bytes, "audio/wav")},
    )
    await container.pipeline.drain()
    await client.post(f"/v1/sessions/{session_id}/close")
    await container.pipeline.drain()

    llm._responses = [json.dumps({"answer": "Hi Pulkit, following up on the prototype."})]  # noqa: SLF001
    suggestions = await client.get(f"/v1/sessions/{session_id}/ask/suggestions")
    assert "Draft a follow-up email based on what was discussed." in suggestions.json()
    response = await client.post(
        f"/v1/sessions/{session_id}/ask",
        json={"question": "Draft a follow-up email based on what was discussed."},
    )
    assert response.status_code == 200, response.text
    assert response.json()["answer"].startswith("Hi Pulkit")
    system, user = llm.calls[-1]
    assert "ONE recorded conversation" in system
    assert "wearable prototype" in user  # the transcript went in


# --- important tasks ------------------------------------------------------------------


async def test_a_task_can_be_marked_important(client: AsyncClient, container: Container) -> None:
    from tests.test_context_fixes import _task

    task = _task(container, "Book the venue", dt.date(2026, 12, 24))
    await container.tasks_repo.put(task)
    response = await client.patch(f"/v1/tasks/{task.id}", json={"important": True})
    assert response.status_code == 200 and response.json()["important"] is True
    listed = (await client.get("/v1/tasks")).json()["tasks"]
    assert listed[0]["important"] is True


# --- export and erase --------------------------------------------------------------------


async def test_export_has_everything_but_secrets_and_erase_removes_it_all(
    client: AsyncClient, container: Container
) -> None:
    from app.models.users import User, hash_password

    async def account(email: str) -> str:
        user = User(email=email, password_hash=hash_password("pw-123456"), display_name="X")
        await container.users_repo.put(user)
        await container.people_repo.put(Person(user_id=user.id, canonical_name="Rohan"))
        await container.sessions_repo.put(make_session("hello").model_copy(update={"user_id": user.id}))
        return user.id

    mine, theirs = await account("a@example.com"), await account("b@example.com")
    q = {"user_id": mine}

    exported = (await client.get("/v1/account/export", params=q)).json()
    data = exported["data"]
    assert len(data["people"]) == 1 and len(data["sessions"]) == 1
    assert data["users"][0]["email"] == "a@example.com"
    assert "password_hash" not in data["users"][0]
    assert set(data) == set(container.collections)  # nothing left out

    wrong = await client.post("/v1/account/erase", params=q, json={"password": "nope"})
    assert wrong.status_code == 403
    done = await client.post("/v1/account/erase", params=q, json={"password": "pw-123456"})
    assert done.status_code == 204
    assert await container.users_repo.get(mine) is None
    assert await container.people_repo.list(user_id=mine) == []
    assert await container.sessions_repo.list(user_id=mine) == []
    # Someone else's account is untouched.
    assert await container.users_repo.get(theirs) is not None
    assert len(await container.people_repo.list(user_id=theirs)) == 1


async def test_health_says_whether_voices_can_be_told_apart(client) -> None:
    body = (await client.get("/v1/health")).json()
    assert isinstance(body["voice_ready"], bool) and body["voice_detail"]
