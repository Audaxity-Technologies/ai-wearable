"""Persisted domain models.

These are the shapes written to storage. API request/response shapes live in
`app.models.dto` and are deliberately separate, so a storage change does not
silently reshape the public API.
"""

from __future__ import annotations

from datetime import datetime

from enum import StrEnum

from pydantic import BaseModel, Field

from app.core.ids import new_id
from app.core.time_utils import utc_now
from app.models.places import CoarsePlace, SessionPlace
from app.models.status import (
    JobStatus,
    JobType,
    SegmentStatus,
    SessionStatus,
)


class StoredModel(BaseModel):
    """Common envelope for anything in the JSON store."""

    id: str = Field(default_factory=new_id)
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)

    def touch(self) -> None:
        self.updated_at = utc_now()


class TranscriptSpan(BaseModel):
    """One timestamped span of transcribed speech, relative to its segment.

    `no_speech_prob`, `avg_logprob` and `compression_ratio` are what the model
    reported about the decode window this span came from, carried through so
    `transcription/confidence.py` can judge it. They describe the window, not
    the span, so neighbouring spans often share one set of values. A driver
    that does not publish them leaves them None, which means no judgement.
    """

    start_s: float
    end_s: float
    text: str
    no_speech_prob: float | None = None
    avg_logprob: float | None = None
    compression_ratio: float | None = None
    #: Who said it, by voice: "self", a person id, "other" (confidently
    #: neither the user nor anyone known), or None (could not tell). See
    #: `services/voice/speakers.py`.
    speaker: str | None = None
    #: Cosine similarity behind `speaker`, for the receipt and for tuning.
    speaker_score: float | None = None


class ParticipationRole(StrEnum):
    """How someone was involved. Not who said which sentence."""

    #: Took part in the conversation.
    SPOKE = "spoke"
    #: Talked about but not present. Worth recording: "what did we say about
    #: Priya" is a real question, and she was not in the room.
    MENTIONED = "mentioned"
    #: The account holder. Kept explicit so the own/owed split does not have
    #: to re-derive it from the people index on every query.
    SELF = "self"


class Participation(BaseModel):
    """One person's involvement in one conversation."""

    person_id: str
    name: str
    role: ParticipationRole = ParticipationRole.SPOKE

    #: "user" when the user said so, "extraction" when the analysis named
    #: them. Kept apart because only the first is certain, and a later
    #: feature that weighs evidence must be able to tell them apart.
    source: str = "user"
    added_at: datetime = Field(default_factory=utc_now)


class Segment(StoredModel):
    """One uploaded audio chunk. `id` is the client-generated UUID."""

    session_id: str
    user_id: str
    seq: int
    started_at: datetime
    duration_s: float
    mime_type: str
    size_bytes: int
    blob_key: str
    source: str = "phone"  # phone | band | upload

    # --- what the recorder measured ---
    #
    # Reported by the device, not derived here. Both are optional because
    # absent evidence must never read as evidence of silence: an older build,
    # a platform without native capture, and a metering failure all arrive
    # with nothing, and all are transcribed.

    #: Loudest sample in the segment, linear 0..32767. The Android capture
    #: service has recorded this on every receipt since native capture
    #: shipped, with a comment saying it is stored "so the threshold can be
    #: raised once there are real numbers" - and then never uploaded it, so
    #: those numbers could not exist. Now they can.
    peak: int | None = None

    #: Milliseconds of the segment the recorder measured as sound. The
    #: duration measure a peak cannot give: one door slam and a sentence
    #: have the same peak and nothing else in common.
    speech_ms: int | None = None

    status: SegmentStatus = SegmentStatus.UPLOADED
    text: str | None = None
    language: str | None = None
    spans: list[TranscriptSpan] = Field(default_factory=list)
    error: str | None = None

    #: When the audio file was removed, leaving everything derived from it
    #: in place.
    #:
    #: The segment is NOT deleted with its audio. The transcript, the
    #: utterances and the analysis are all still true, and a record saying
    #: "there was 45 seconds here and the audio is gone" is honest; one
    #: that vanished would make the day look like it had never been
    #: recorded, which is the single thing the capture receipt exists to
    #: prevent.
    audio_deleted_at: datetime | None = None

    #: Why transcription was never attempted, from `transcription/gate.py`.
    #: Set only on `SKIPPED` segments, and shown to the user on the capture
    #: receipt: a skip they can read and judge beats a silent absence.
    skip_reason: str = ""
    skip_detail: str = ""

    #: Roughly where this chunk was recorded. `None` whenever the user has not
    #: opted in, or the device had no fix - and `None` stays `None`: a place
    #: is never inferred from a neighbouring segment. Lives on the segment
    #: rather than the session because people walk from the office to a cafe
    #: mid-conversation.
    place: CoarsePlace | None = None


class Session(StoredModel):
    """One conversation. Groups segments and carries the pipeline status."""

    user_id: str
    tz: str
    started_at: datetime
    status: SessionStatus = SessionStatus.OPEN
    title: str | None = None
    closed_at: datetime | None = None
    #: The phone never said this was over, so the server ended it after hours
    #: of quiet (`SessionService.finish_left_open`). Audio that turns up later
    #: opens it again; a recording the phone ended itself stays ended.
    closed_by_server: bool = False

    segment_ids: list[str] = Field(default_factory=list)
    duration_s: float = 0.0
    language: str | None = None
    transcript: str | None = None

    #: Where this conversation happened, busiest first. Derived from the
    #: segments at close time; the per-segment records remain the truth.
    places: list[SessionPlace] = Field(default_factory=list)

    #: Who was in this conversation, as told to us by the user.
    #:
    #: This is the one piece of attribution evidence that is **certain**. A
    #: voiceprint is probabilistic and an extracted owner is the model's
    #: reading of the words; "Pulkit was here" is a fact only the user has,
    #: and it does not degrade with noise, distance or accent.
    #:
    #: It does NOT claim who spoke which sentence. A three-person
    #: conversation labelled with three people says all three were present,
    #: nothing more - which is why the query it powers reads "in
    #: conversations with Pulkit" rather than "said by Pulkit".
    participants: list[Participation] = Field(default_factory=list)

    #: The user's voice was enrolled when this was transcribed, so a line
    #: that does not carry their tag was not recognised as theirs. Without
    #: this, "no tag" and "nobody could have been tagged" look the same, and
    #: the first must never be read as the user speaking.
    owner_voice_known: bool = False

    #: Kept out of everything but the Private screen while the lock is on.
    #: Enforced by the stores, not by each screen: `repositories/private.py`.
    private: bool = False

    failed_stage: str | None = None
    error: str | None = None
    retry_count: int = 0
    #: Times the server re-ran a failed analysis on its own. Capped, so a
    #: transcript the models cannot handle is not paid for forever.
    analysis_auto_retries: int = 0

    @property
    def is_open(self) -> bool:
        return self.status is SessionStatus.OPEN


class Job(StoredModel):
    """A persisted unit of pipeline work.

    The in-memory queue is only a scheduler; this record is what makes the
    pipeline resumable after a crash.
    """

    type: JobType
    session_id: str
    segment_id: str | None = None
    status: JobStatus = JobStatus.PENDING
    attempts: int = 0
    last_error: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
