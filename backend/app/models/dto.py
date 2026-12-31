"""API request and response shapes."""

from __future__ import annotations

import datetime as dt
from datetime import date, datetime, time
from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, Field

from app.models.actions import Action, ActionEvent, ActionStatus, ActionType, CarryState
from app.models.ask import AskMode
from app.models.analysis import (
    AnalysisItem,
    ConversationAnalysis,
    DateResolution,
    DroppedItem,
    Note,
    Participant,
    SpeechAct,
)
from app.models.domain import Segment, Session, TranscriptSpan
from app.models.memory import (
    Memory,
    MemoryBasis,
    MemoryKind,
    MemoryLayer,
    Rejection,
)
from app.models.review import ReviewAnswer
from app.models.tasks import Task, TaskStatus
from app.models.domain import Participation
from app.models.places import CoarsePlace, SessionPlace
from app.models.status import SegmentStatus, SessionStatus


class OpenSessionRequest(BaseModel):
    tz: str = Field(description="IANA timezone, e.g. Asia/Kolkata")
    started_at: datetime | None = Field(
        default=None,
        description="Client start time with UTC offset. Defaults to now.",
    )
    title: str | None = None


class SessionSummary(BaseModel):
    id: str
    user_id: str
    status: SessionStatus
    tz: str
    title: str | None
    started_at: datetime
    closed_at: datetime | None
    duration_s: float
    segment_count: int
    language: str | None
    updated_at: datetime
    failed_stage: str | None = None
    error: str | None = None
    #: Where the conversation happened, busiest first. Empty whenever place
    #: capture is off, which is the default.
    places: list[SessionPlace] = Field(default_factory=list)
    #: Who the user told us was here. Certain, unlike a voiceprint - and it
    #: records presence, not who spoke which sentence.
    participants: list[Participation] = Field(default_factory=list)
    private: bool = False

    @classmethod
    def from_domain(cls, session: Session) -> SessionSummary:
        return cls(
            private=session.private,
            id=session.id,
            user_id=session.user_id,
            status=session.status,
            tz=session.tz,
            title=session.title,
            started_at=session.started_at,
            closed_at=session.closed_at,
            duration_s=session.duration_s,
            segment_count=len(session.segment_ids),
            language=session.language,
            updated_at=session.updated_at,
            failed_stage=session.failed_stage,
            error=session.error,
            places=session.places,
            participants=session.participants,
        )


class SessionList(BaseModel):
    sessions: list[SessionSummary]


class IngestAccepted(BaseModel):
    """Returned by the ingest endpoint.

    `duplicate` is true when this segment_id was already stored, which is the
    normal outcome of a client retry.
    """

    segment_id: str
    session_id: str
    status: SegmentStatus
    duplicate: bool = False


class SegmentTranscript(BaseModel):
    segment_id: str
    seq: int
    started_at: datetime
    duration_s: float
    status: SegmentStatus
    text: str | None
    language: str | None
    spans: list[TranscriptSpan]
    error: str | None = None
    place: CoarsePlace | None = None

    @classmethod
    def from_domain(cls, segment: Segment) -> SegmentTranscript:
        return cls(
            segment_id=segment.id,
            seq=segment.seq,
            started_at=segment.started_at,
            duration_s=segment.duration_s,
            status=segment.status,
            text=segment.text,
            language=segment.language,
            spans=segment.spans,
            error=segment.error,
            place=segment.place,
        )


class TranscriptResponse(BaseModel):
    session_id: str
    status: SessionStatus
    language: str | None
    transcript: str | None
    segments: list[SegmentTranscript]


class AnalysisResponse(BaseModel):
    """Structured analysis for one session.

    `needs_clarification` is surfaced per item so the app can ask instead of
    scheduling a guess, and `dropped` is exposed so prompt regressions are
    visible during development rather than silent.
    """

    session_id: str
    title: str
    summary: str
    participants: list[Participant]
    projects: list[str]
    topics: list[str]
    items: list[AnalysisItem]
    #: conversation, meeting or learning (a lecture, talk, podcast, video).
    kind: str = "conversation"
    #: The recording's content as topics and short points, to skim again.
    notes: list[Note] = []
    actionable_count: int
    needs_clarification_count: int
    dropped: list[DroppedItem]
    degraded: bool
    degraded_reason: str | None
    provider: str
    model: str
    repair_attempted: bool

    @classmethod
    def from_domain(cls, analysis: ConversationAnalysis) -> AnalysisResponse:
        return cls(
            session_id=analysis.session_id,
            title=analysis.title,
            summary=analysis.summary,
            participants=analysis.participants,
            projects=analysis.projects,
            topics=analysis.topics,
            items=analysis.items,
            kind=analysis.kind,
            notes=analysis.notes,
            actionable_count=len(analysis.actionable_items),
            needs_clarification_count=sum(
                1 for item in analysis.items if item.needs_clarification
            ),
            dropped=analysis.dropped,
            degraded=analysis.degraded,
            degraded_reason=analysis.degraded_reason,
            provider=analysis.provider,
            model=analysis.model,
            repair_attempted=analysis.repair_attempted,
        )


class MemoryResponse(BaseModel):
    """One memory, with the provenance that justifies it."""

    id: str
    kind: MemoryKind
    name: str
    content: str
    #: How settled this is: `decided` was settled on tape, `observed` was
    #: stated but not agreed. A client can say "you decided" for one and
    #: "it was mentioned that" for the other, which is the difference
    #: between a record and a claim.
    basis: MemoryBasis
    #: Whether this has been adjudicated: `short_term` is heard and recorded,
    #: `long_term` is corroborated, `archive` is settled as no longer live. A
    #: client that says "you decided" should be reading long-term rows.
    layer: MemoryLayer
    #: When a judgement is due on a short-term row. Past it, the row is
    #: unchanged and `needs_adjudication` is true - never hidden.
    adjudicate_by: datetime | None = None
    #: Which rule promoted it, and when. Empty while short-term.
    promotion_basis: str = ""
    promoted_at: datetime | None = None
    #: Why it is no longer current. Empty while live.
    retired_reason: str = ""
    #: What it is about: a project, a person, or the work itself.
    subject: str = ""
    #: How the owner in `attributes` was established. An owner nobody can
    #: evidence reads identically to one the user stated without this.
    owner_evidence: str = ""
    attributes: dict[str, str]
    confidence: float
    mention_count: int
    first_seen: datetime | None
    last_seen: datetime | None
    source_session_ids: list[str]
    source_quotes: list[str]
    conflicts_with: list[str]
    has_conflict: bool
    is_cross_conversation: bool
    # Bi-temporal validity (phase E). `is_current` is the one a client
    # needs most: whether this is the version still believed.
    observed_at: datetime | None = None
    valid_from: datetime | None = None
    valid_to: datetime | None = None
    superseded_by: str | None = None
    is_current: bool = True
    #: Set when a person corrected this row, so the app can say so rather
    #: than presenting a human decision as the pipeline's conclusion.
    corrected_at: datetime | None = None
    correction: str | None = None
    #: Only set on search results.
    score: float | None = None
    matched_terms: list[str] | None = None

    @classmethod
    def from_domain(
        cls,
        memory: Memory,
        *,
        score: float | None = None,
        matched_terms: list[str] | None = None,
    ) -> MemoryResponse:
        return cls(
            id=memory.id,
            kind=memory.kind,
            name=memory.name,
            content=memory.content,
            basis=memory.basis,
            layer=memory.layer,
            adjudicate_by=memory.adjudicate_by,
            promotion_basis=memory.promotion_basis,
            promoted_at=memory.promoted_at,
            retired_reason=memory.retired_reason,
            subject=memory.subject,
            owner_evidence=memory.owner_evidence,
            attributes=memory.attributes,
            confidence=memory.confidence,
            mention_count=memory.mention_count,
            first_seen=memory.first_seen,
            last_seen=memory.last_seen,
            source_session_ids=memory.source_session_ids,
            source_quotes=memory.source_quotes,
            conflicts_with=memory.conflicts_with,
            has_conflict=memory.has_conflict,
            is_cross_conversation=memory.is_cross_conversation,
            observed_at=memory.observed_at,
            valid_from=memory.valid_from,
            valid_to=memory.valid_to,
            superseded_by=memory.superseded_by,
            is_current=memory.is_current,
            corrected_at=memory.corrected_at,
            correction=memory.correction,
            score=score,
            matched_terms=matched_terms,
        )


class ReviewAnswerRequest(BaseModel):
    """What the user said to a loop review card. One field, three values."""

    answer: ReviewAnswer


class MemoryCorrection(BaseModel):
    """A fact rewritten by the person it belongs to."""

    content: str = Field(min_length=1, max_length=2000)
    #: Optional: the short label as well, when the name itself was wrong.
    name: str | None = Field(default=None, max_length=200)


class MemoryList(BaseModel):
    memories: list[MemoryResponse]
    total: int


class RejectionResponse(BaseModel):
    """A fact the owner deleted, as it is shown back to them.

    Readable on purpose: "why has it stopped recording X" and "why is it still
    recording Y" are both questions this list answers, and a feature that
    changes extraction invisibly is one nobody can debug.
    """

    id: str
    content: str
    name: str = ""
    kind: str | None = None
    rejected_at: datetime
    #: Whether this one is inside the window and budget that extraction sees.
    #: The record is kept either way; only the newest few are ever shown.
    in_use: bool = False

    @classmethod
    def from_domain(
        cls, rejection: "Rejection", *, in_use: bool
    ) -> "RejectionResponse":
        return cls(
            id=rejection.id,
            content=rejection.content,
            name=rejection.name,
            kind=rejection.kind.value if rejection.kind else None,
            rejected_at=rejection.created_at,
            in_use=in_use,
        )


class RejectionList(BaseModel):
    rejections: list[RejectionResponse]
    total: int
    #: How many are actually reaching the model right now.
    in_use: int


class MemorySearchResponse(BaseModel):
    query: str
    results: list[MemoryResponse]
    total: int


class TaskResponse(BaseModel):
    id: str
    title: str
    owner: str
    act: SpeechAct
    status: TaskStatus
    project: str | None
    tz: str
    due_date: date | None
    due_time: time | None
    due_raw: str | None
    due_resolution: DateResolution
    needs_clarification: bool
    is_overdue: bool
    source_session_ids: list[str]
    source_quotes: list[str]
    edited: bool
    completed_at: datetime | None
    important: bool = False

    #: Why we believe the owner, and who else it could have been. Sent to
    #: the client rather than kept server-side: an attribution the user
    #: cannot interrogate is one they have to take on trust, and this is
    #: the claim the whole product rests on.
    owner_evidence: str = "unknown"
    owner_candidates: list[str] = Field(default_factory=list)
    #: "mine", "shared", "theirs" or "unattributed". Decided here, so no
    #: screen has to work out whose a task is from an owner string.
    side: str = "unattributed"
    #: The voice that said it: "You", a name, "Speaker 2", or None.
    said_by: str | None = None
    #: Minutes, when the user said how long. None is not known.
    duration_min: int | None = None
    by_hand: bool = False

    @classmethod
    def from_domain(
        cls, task: Task, *, overdue: bool = False, side: str = "unattributed"
    ) -> TaskResponse:
        return cls(
            side=side,
            said_by=task.said_by,
            id=task.id,
            title=task.title,
            owner=task.owner,
            act=task.act,
            status=task.status,
            project=task.project,
            tz=task.tz,
            due_date=task.due_date,
            due_time=task.due_time,
            due_raw=task.due_raw,
            due_resolution=task.due_resolution,
            needs_clarification=task.needs_clarification,
            is_overdue=overdue,
            owner_evidence=task.owner_evidence,
            owner_candidates=list(task.owner_candidates),
            source_session_ids=task.source_session_ids,
            source_quotes=task.source_quotes,
            edited=task.edited,
            completed_at=task.completed_at,
            important=task.important,
            duration_min=task.duration_min,
            by_hand=task.by_hand,
        )


class TaskList(BaseModel):
    tasks: list[TaskResponse]
    total: int


#: A task is a piece of a day: five minutes at least, a day at most.
TaskMinutes = Annotated[int, Field(ge=5, le=24 * 60)]


class CreateTaskRequest(BaseModel):
    """Something the user typed in themselves."""

    #: Made by the app, so pressing Add again after a lost reply adds one task.
    id: UUID | None = None
    title: str = Field(min_length=1, max_length=300)
    tz: str = Field(description="IANA timezone, e.g. Asia/Kolkata")
    due_date: date | None = None
    due_time: time | None = None
    duration_min: TaskMinutes | None = None


class UpdateTaskRequest(BaseModel):
    title: str | None = None
    owner: str | None = None
    status: TaskStatus | None = None
    due_date: date | None = None
    due_time: time | None = None
    duration_min: TaskMinutes | None = None
    project: str | None = None
    clear_due: bool = False
    important: bool | None = None


class ActionResponse(BaseModel):
    """A proposed action, with everything the approval card needs."""

    id: str
    type: ActionType
    title: str
    status: ActionStatus
    reason: str
    payload: dict[str, str]
    project: str | None
    needs_clarification: bool
    source_session_id: str
    source_quote: str
    task_id: str | None
    edited: bool
    decided_at: datetime | None
    executed_at: datetime | None
    rejection_reason: str | None
    execution_result: str | None
    history: list[ActionEvent]
    carry: CarryState = CarryState.NONE
    carry_result: str | None = None

    @classmethod
    def from_domain(cls, action: Action) -> ActionResponse:
        return cls(
            id=action.id,
            type=action.type,
            title=action.title,
            status=action.status,
            reason=action.reason,
            payload=action.payload,
            project=action.project,
            needs_clarification=action.needs_clarification,
            source_session_id=action.source_session_id,
            source_quote=action.source_quote,
            task_id=action.task_id,
            edited=action.edited,
            decided_at=action.decided_at,
            executed_at=action.executed_at,
            rejection_reason=action.rejection_reason,
            execution_result=action.execution_result,
            history=action.history,
            carry=action.carry,
            carry_result=action.carry_result,
        )


class ActionList(BaseModel):
    actions: list[ActionResponse]
    total: int
    needs_clarification_count: int = 0


class UpdateActionRequest(BaseModel):
    # `dt.date` / `dt.time` are qualified because these field names shadow the
    # bare type names inside the class body.
    title: str | None = None
    date: dt.date | None = None
    time: dt.time | None = None
    type: ActionType | None = None
    #: The text of a drafted message.
    message: str | None = Field(default=None, max_length=2000)


class RejectActionRequest(BaseModel):
    reason: str | None = None


class AskRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    #: Used to resolve "today" when the answer involves dates.
    tz: str = "UTC"
    limit: int = Field(default=8, ge=1, le=20)
    #: auto: advice when the question asks what to do ("should I ...?",
    #: "kya karna chahiye"), an answer otherwise.
    mode: AskMode = AskMode.AUTO
    #: What this app knows how to do with an answer. "plan": it can look in
    #: the phone's calendar, so "am I free?" is handed back to it.
    can: list[str] = Field(default_factory=list, max_length=10)


class HealthResponse(BaseModel):
    status: str
    app_env: str
    transcription_provider: str
    transcription_ready: bool
    transcription_detail: str
    llm_provider: str
    llm_ready: bool
    llm_detail: str
    pipeline_pending_jobs: int
    #: Semantic retrieval. Not part of `status`: without it questions are
    #: still answered, on keywords, with worse recall for paraphrase.
    embedding_provider: str = "none"
    embedding_ready: bool = False
    embedding_detail: str = "keyword retrieval only"
    speech_provider: str = "none"
    speech_ready: bool = False
    speech_detail: str = "speech is turned off"
    #: Whether a voice can be told from another here. False on a server with
    #: no voice model, where every line is nobody's.
    voice_ready: bool = False
    voice_detail: str = "voice recognition is not in use"
    #: "json" or "postgres", with vectors' home: "file" or "pgvector".
    storage: str = "json"
    storage_ready: bool = True
    storage_detail: str = "json files"

    #: Whether data at rest is encrypted, and with what. Reported because
    #: "is my data protected" should be answerable without reading the
    #: config, and never says anything about the key itself.
    encryption: str = "off: data is stored unencrypted"


class ErrorResponse(BaseModel):
    code: str
    message: str


class MemoryChange(BaseModel):
    """A fact that has been revised, and how often.

    The sentence no to-do list can produce: "your launch date has moved four
    times". `change_count` counts closed validity intervals, so a fact heard
    once and never revised is zero rather than one.
    """

    key: str
    name: str
    change_count: int
    current: MemoryResponse | None = None
