"""P2: secrets said aloud are removed, and ordinary numbers are not.

The negatives matter as much as the positives: a redactor that eats amounts,
dates and phone numbers destroys the record it was built to protect.
"""

from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from httpx import AsyncClient

from app.container import Container
from app.core.time_utils import utc_now
from app.models.domain import Segment, Session, TranscriptSpan
from app.models.memory import Memory, MemoryKind
from app.models.utterances import Utterance
from app.repositories.json_repo import JsonRepository
from app.services import redaction, redaction_sweep
from app.services.redaction import (
    AADHAAR,
    ACCOUNT,
    CARD,
    CREDENTIAL,
    ONE_TIME_CODE,
    PASSWORD,
    digit_runs,
    placeholder,
    redact,
    redact_spans,
    verhoeff_valid,
)
from app.services.transcription.fake_driver import FakeTranscriptionDriver


def _found(text: str, context: tuple[str, ...] = ()) -> dict[str, int]:
    return dict(redact(text, context=context).found)


def _aadhaar() -> str:
    """A Verhoeff-valid 12-digit number starting 2-9 (not a real person's)."""
    stem = "23456789012"
    for check in "0123456789":
        if verhoeff_valid(stem + check):
            return stem + check
    raise AssertionError


# --- reading numbers as they are spoken ------------------------------------


@pytest.mark.parametrize(
    ("text", "digits"),
    [
        ("four eight two nine one three", "482913"),
        ("It's 4829 13.", "482913"),
        ("double seven three one", "7731"),
        ("nine oh four two", "9042"),
        ("98, 76, 54", "987654"),
    ],
)
def test_digit_runs_read_words_and_figures(text: str, digits: str) -> None:
    assert [run.digits for run in digit_runs(text)] == [digits]


def test_oh_does_not_start_a_number() -> None:
    assert digit_runs("Oh, it's fine") == []


# --- what must be removed ---------------------------------------------------


@pytest.mark.parametrize(
    ("context", "text", "category", "kept"),
    [
        (("Can you read me the OTP for the courier portal?",),
         "It's four eight two nine one three.", ONE_TIME_CODE, "It's "),
        ((), "Your OTP is 482913, do not share it.", ONE_TIME_CODE, "do not share it"),
        ((), "My PIN is 4829.", ONE_TIME_CODE, "My PIN is"),
        ((), "The verification code was 7 7 3 1.", ONE_TIME_CODE, "verification code"),
        ((), "The wifi password is lumen at twenty twenty six, I'll stick it on the fridge.",
         PASSWORD, "I'll stick it on the fridge"),
        (("What's the password for the router?",), "It's sunflower42.", PASSWORD, "It's"),
        (("What's the wifi password?",), "Yeah, lumen at twenty twenty six.", PASSWORD, "Yeah"),
        ((), "My card number is 4111 1111 1111 1111.", CARD, "My card number is"),
        ((), "My account number is 0123 4567 8901.", ACCOUNT, "account number"),
        ((), "The key is sk-abcdefghijklmnopqrstuvwx.", CREDENTIAL, "The key is"),
    ],
)
def test_secrets_are_replaced_and_the_rest_kept(
    context: tuple[str, ...], text: str, category: str, kept: str
) -> None:
    result = redact(text, context=context)
    assert dict(result.found) == {category: 1}
    assert placeholder(category) in result.text
    assert kept in result.text


def test_an_aadhaar_number_needs_its_checksum_not_a_cue() -> None:
    number = _aadhaar()
    spaced = f"{number[:4]} {number[4:8]} {number[8:]}"
    assert _found(f"Note this down, {spaced}.") == {AADHAAR: 1}
    # One digit off fails the checksum and is an ordinary number.
    wrong = number[:-1] + str((int(number[-1]) + 1) % 10)
    assert _found(f"Note this down, {wrong}.") == {}


# --- what must be left alone ------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "Twelve hundred signups on day one, and 1,200 schools.",
        "Call me on 98765 43210.",
        "Let's move to seven ninety nine for new users.",
        "Six crore at a thirty crore valuation.",
        "Set an alarm for tomorrow at 6.",
        "The meeting is at 4:30 in room 1204.",
        "Pin the 2024 roadmap to the channel.",
        "The code review is at 4.",
        "The password is wrong, reset it.",
        "The password was changed yesterday.",
        "I forgot my password again.",
        "My card got declined, 4111 1111 1111 1112.",  # fails Luhn
        "We shipped 4829 units in March.",
    ],
)
def test_ordinary_numbers_and_talk_about_secrets_are_kept(text: str) -> None:
    assert redact(text).text == text


@pytest.mark.parametrize(
    "reply", ["No idea.", "I don't remember, ask Pulkit.", "Why do you need it?"]
)
def test_a_non_answer_to_a_password_question_is_kept(reply: str) -> None:
    assert redact(reply, context=("What's the password?",)).text == reply


def test_a_cue_far_from_the_number_licenses_nothing() -> None:
    text = (
        "We talked about the OTP flow for the app at length, the retries, "
        "the timeouts, the copy on the screen, and then we moved on to the "
        "budget, which came to 4829 for the quarter."
    )
    assert redact(text).text == text


# --- spans, in order ----------------------------------------------------------


def test_spans_carry_the_cue_forward_and_keep_their_timing() -> None:
    spans = [
        TranscriptSpan(start_s=0, end_s=2, text="Can you read me the OTP?"),
        TranscriptSpan(start_s=2, end_s=4, text="One second."),
        TranscriptSpan(start_s=4, end_s=6, text="It's 4 8 2 9 1 3."),
    ]
    out, found = redact_spans(spans)
    assert dict(found) == {ONE_TIME_CODE: 1}
    assert out[0].text == spans[0].text  # the cue itself is kept
    assert out[2].text == f"It's {placeholder(ONE_TIME_CODE)}."
    assert (out[2].start_s, out[2].end_s) == (4, 6)


def test_the_previous_segments_tail_is_context() -> None:
    spans = [TranscriptSpan(start_s=0, end_s=2, text="four eight two nine")]
    out, _ = redact_spans(spans, context=["Read me the OTP please."])
    assert out[0].text == placeholder(ONE_TIME_CODE)


# --- end to end: nothing secret is ever written -----------------------------

SAID = (
    "Can you read me the OTP for the courier portal?",
    "It's four eight two nine one three.",
    "We need to finish the investor pitch by Friday.",
    "The wifi password is lumen at twenty twenty six, I'll stick it on the fridge.",
)


@pytest.fixture
def driver() -> FakeTranscriptionDriver:
    return FakeTranscriptionDriver(lines=SAID)


async def test_a_recording_never_stores_what_was_redacted(
    client: AsyncClient, container: Container
) -> None:
    params = {"user_id": "dev-user"}
    session_id = (
        await client.post("/v1/sessions", json={"tz": "Asia/Kolkata"}, params=params)
    ).json()["id"]
    await client.post(
        "/v1/ingest/audio",
        data={
            "segment_id": str(uuid.uuid4()),
            "session_id": session_id,
            "seq": "0",
            "started_at": utc_now().isoformat(),
            "duration_s": "20.0",
        },
        files={"file": ("seg0.wav", b"0" * 4096, "audio/wav")},
        params=params,
    )
    await client.post(f"/v1/sessions/{session_id}/close", params=params)
    await container.pipeline.drain()

    store = container.settings.store_dir
    container_text = "\n".join(
        [
            (await container.sessions_repo.get(session_id)).transcript or "",
            *[s.text for s in await container.segments_repo.list(session_id=session_id)],
            *[u.text for u in await container.utterances_repo.list(session_id=session_id)],
        ]
    )
    assert "investor pitch" in container_text  # the conversation is kept
    assert placeholder(ONE_TIME_CODE) in container_text
    for secret in ("four eight two nine one three", "lumen", "482913"):
        assert secret not in container_text
    # Nor anywhere on disk, in any store: the files are encrypted in
    # production, but here they are plaintext, which makes this check real.
    for path in store.glob("*.json"):
        raw = path.read_text(encoding="utf-8", errors="ignore")
        assert "four eight two nine" not in raw and "lumen at" not in raw, path.name


# --- the sweep: what was stored before the rules ------------------------------


async def test_the_sweep_redacts_old_records_once(tmp_path: Path) -> None:
    segments = JsonRepository(tmp_path / "seg.json", Segment)
    utterances = JsonRepository(tmp_path / "utt.json", Utterance)
    sessions = JsonRepository(tmp_path / "ses.json", Session)
    memories = JsonRepository(tmp_path / "mem.json", Memory)
    now = utc_now()
    await sessions.put(Session(id="s1", user_id="u", tz="UTC", started_at=now,
                               transcript="old transcript"))
    for seq, line in enumerate(["Read me the OTP.", "It's 4 8 2 9 1 3."]):
        await segments.put(Segment(
            id=f"g{seq}", session_id="s1", user_id="u", seq=seq, started_at=now,
            duration_s=5, mime_type="audio/m4a", size_bytes=1, blob_key=f"b{seq}",
            text=line, spans=[TranscriptSpan(start_s=0, end_s=5, text=line)],
        ))
        await utterances.put(Utterance(
            user_id="u", session_id="s1", segment_id=f"g{seq}", seq=seq,
            text=line, started_at=now, ended_at=now,
        ))
    await memories.put(Memory(
        user_id="u", kind=MemoryKind.FACT, key="courier-login", name="Courier login",
        content="The OTP is 482913.", source_quotes=["the OTP is 482913"],
    ))

    report = await redaction_sweep.sweep(
        segments=segments, utterances=utterances, sessions=sessions,
        derived={"memories": memories},
    )
    assert report["segments"] == {ONE_TIME_CODE: 1}
    assert report["utterances"] == {ONE_TIME_CODE: 1}
    assert report["memories"] == {ONE_TIME_CODE: 2}

    session = await sessions.get("s1")
    assert session.transcript == f"Read me the OTP.\nIt's {placeholder(ONE_TIME_CODE)}."
    memory = (await memories.list())[0]
    assert "482913" not in memory.content + "".join(memory.source_quotes)

    again = await redaction_sweep.sweep(
        segments=segments, utterances=utterances, sessions=sessions,
        derived={"memories": memories},
    )
    assert not any(again.values())  # idempotent: placeholders are not secrets


async def test_the_startup_sweep_runs_once_per_rules_version(
    container: Container,
) -> None:
    assert await redaction_sweep.sweep_if_rules_changed(container) is not None
    assert await redaction_sweep.sweep_if_rules_changed(container) is None


def test_placeholders_read_as_what_happened() -> None:
    assert redaction.placeholder(PASSWORD) == "[redacted: password]"
