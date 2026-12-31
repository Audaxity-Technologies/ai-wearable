"""Question answering over the user's own history.

Retrieval returns labelled sources; the model cites them by **number**, not by
UUID. Asking a model to reproduce a 36-character identifier invites silent
transcription errors, and a citation that does not resolve is worse than no
citation at all.
"""

from __future__ import annotations

import datetime as dt
from enum import StrEnum

from pydantic import BaseModel, Field

from app.models.plan import PlanQuestion


class AskMode(StrEnum):
    AUTO = "auto"
    ANSWER = "answer"
    ADVICE = "advice"


class SourceKind(StrEnum):
    CONVERSATION = "conversation"
    MEMORY = "memory"
    TASK = "task"
    #: A decision, its outcome and lesson, citing the lines it rests on.
    EXPERIENCE = "experience"
    #: When, where and with whom conversations recur: a count, not a reading.
    ROUTINE = "routine"
    #: A line of who the person is, citing what it rests on.
    PROFILE = "profile"


class RetrievedItem(BaseModel):
    """One piece of grounding material, with where it came from."""

    #: 1-based label the model cites. Stable within a single answer only.
    label: int
    kind: SourceKind
    id: str
    session_id: str | None = None
    title: str
    content: str
    quotes: list[str] = Field(default_factory=list)
    occurred_at: dt.datetime | None = None
    #: A task's deadline, so "what is due tomorrow" can be answered by date.
    due_date: dt.date | None = None
    #: With an embedder: similarity, plus a bounded keyword boost, plus
    #: priors as tie-breakers. Without: field-weighted BM25 plus priors
    #: (corroboration, a contradiction, recency, task intent). Comparable
    #: within one answer; not across queries.
    score: float = 0.0
    #: Cosine similarity of the question to this row's best-matching text
    #: (for a conversation, its most similar sentence). `None` when ranked on
    #: keywords alone.
    similarity: float | None = None

    matched_terms: list[str] = Field(default_factory=list)


class RetrievalResult(BaseModel):
    query: str
    terms: list[str] = Field(default_factory=list)
    items: list[RetrievedItem] = Field(default_factory=list)
    #: term -> other forms it was also searched as. Shown to the user, so a
    #: result found via a synonym or another script is never passed off as a
    #: literal match on what they typed.
    expansions: dict[str, list[str]] = Field(default_factory=dict)

    @property
    def is_empty(self) -> bool:
        return not self.items


class RawAnswer(BaseModel):
    """The model's output contract for an answer."""

    model_config = {"extra": "forbid"}

    answer: str = ""
    #: Labels from the supplied sources. Anything outside the supplied range
    #: is dropped as an invented citation.
    sources: list[int] = Field(default_factory=list)
    #: False when the sources do not actually settle the question.
    confident: bool = True


class RawAdvice(RawAnswer):
    """The advisor's output contract: an answer, plus whether any source
    was a real precedent at all."""

    no_precedent: bool = False


class AnswerSource(BaseModel):
    """A citation the app can turn into a tap-through."""

    label: int
    kind: SourceKind
    id: str
    session_id: str | None
    title: str
    occurred_at: dt.datetime | None
    quotes: list[str] = Field(default_factory=list)


class AskResult(BaseModel):
    question: str
    answer: str
    #: True when the answer rests on retrieved material. False means the
    #: system is saying "I don't have that", which is a valid outcome.
    grounded: bool
    confident: bool = True
    sources: list[AnswerSource] = Field(default_factory=list)
    retrieved_count: int = 0
    #: Citations the model produced that did not resolve to a supplied source.
    dropped_citations: list[int] = Field(default_factory=list)
    provider: str = "none"
    model: str = "none"
    degraded: bool = False
    degraded_reason: str | None = None
    #: "answer" for what happened, "advice" for what to do. Advice answers
    #: only from the person's own precedents.
    mode: str = "answer"
    #: Advice only: nothing in their history was a real precedent, so no
    #: recommendation was given.
    no_precedent: bool = False
    #: Text the model put in quotation marks that no supplied source
    #: contains. Never empty on a confident answer.
    unverified_quotes: list[str] = Field(default_factory=list)
    #: The answer cut into parts small enough to speak one at a time
    #: (`POST /v1/speech`), at sentence boundaries.
    speech_parts: list[str] = Field(default_factory=list)
    #: "Am I free Thursday at 4?" The answer is in a calendar only the phone
    #: can see, so `answer` is empty and the app works it out from this.
    plan: PlanQuestion | None = None


class VoiceAskResult(BaseModel):
    """A question asked aloud: what was heard, and the answer to it."""

    #: What speech to text heard. Shown, so a misheard question is visible
    #: rather than silently answered.
    transcript: str
    language: str | None = None
    transcribed_by: str = "unknown"
    result: AskResult
