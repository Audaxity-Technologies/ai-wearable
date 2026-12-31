"""Tasks: commitments the user is on the hook for.

A task is created only from an *actionable* speech act - a commitment, an
assignment or a requirement. Suggestions and open questions never become
tasks, because telling someone they owe work they never agreed to is the
fastest way to make an assistant untrustworthy.
"""

from __future__ import annotations

import datetime as dt
from enum import StrEnum

from pydantic import Field, field_validator

from app.models.analysis import DateResolution, SpeechAct, is_placeholder_name
from app.models.domain import StoredModel


class TaskStatus(StrEnum):
    PENDING = "pending"
    DONE = "done"
    CANCELLED = "cancelled"


class Task(StoredModel):
    user_id: str
    title: str
    owner: str
    act: SpeechAct
    status: TaskStatus = TaskStatus.PENDING
    #: Marked by the user. Sorts first and is never inferred.
    important: bool = False
    project: str | None = None

    #: The timezone of the conversation that produced this task. Overdue is
    #: judged in the user's own day, not UTC's.
    #: The resolved `Person`, when the owner string denoted somebody we
    #: could identify. `None` for "unknown", "group" and for a name seen for
    #: the first time in a conversation we could not attribute - all of which
    #: are correct answers, not gaps.
    owner_person_id: str | None = None

    #: WHY we believe the owner. Shown to the user rather than only
    #: stored: an attribution the user cannot interrogate is one they have
    #: to take on trust, and this is the claim the product is built on.
    owner_evidence: str = "unknown"

    #: Who could have said it, when the speaker could not be pinned down.
    #: Non-empty only for `unresolved_speaker`, where the app can ask in
    #: one tap instead of guessing or going silent.
    owner_candidates: list[str] = Field(default_factory=list)

    @field_validator("owner_candidates")
    @classmethod
    def real_names_only(cls, value: list[str]) -> list[str]:
        """"Who said it? User" is not a question anyone can answer."""
        return [name for name in value if not is_placeholder_name(name)]

    tz: str = "UTC"
    due_date: dt.date | None = None
    due_time: dt.time | None = None
    due_raw: str | None = None
    due_resolution: DateResolution = DateResolution.NONE
    #: How long it takes, when the user said so. None is "nobody knows": the
    #: app then assumes an hour in the plan and says that it is a guess.
    duration_min: int | None = None

    # --- provenance ---
    source_session_ids: list[str] = Field(default_factory=list)
    source_quotes: list[str] = Field(default_factory=list)

    #: Stable identity across conversations, so re-discussing the same
    #: commitment updates one task instead of creating a second.
    dedupe_key: str = ""

    #: Who said the sentence, when a voice told us: "You", a name,
    #: "Speaker 2", "Someone else". Not always the owner - someone else
    #: asking the user to do something makes a task of the user's.
    said_by: str | None = None

    completed_at: dt.datetime | None = None
    edited: bool = False
    #: Typed in by the user. It belongs to no conversation, even once one
    #: mentions it, so deleting that conversation must not take it along.
    by_hand: bool = False

    @property
    def needs_clarification(self) -> bool:
        """A deadline was implied but could not be pinned down."""
        return self.due_resolution is DateResolution.AMBIGUOUS

    @property
    def is_open(self) -> bool:
        return self.status is TaskStatus.PENDING

    def is_overdue(self, today: dt.date) -> bool:
        """Overdue only when a date was resolved confidently.

        An ambiguous "next week" must never be reported as overdue: we do not
        know when it was due, so we cannot claim it has passed.
        """
        if not self.is_open or self.due_date is None:
            return False
        if self.due_resolution is not DateResolution.CONFIDENT:
            return False
        return self.due_date < today
