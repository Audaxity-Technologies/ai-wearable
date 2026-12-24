"""Conversation analysis schema.

Two layers on purpose:

- `RawAnalysis` is what the LLM is asked to produce. It carries the *verbatim*
  due phrase ("by Friday") and never a calculated date, because LLMs are
  unreliable at date arithmetic.
- `ConversationAnalysis` is what we store, after Python has resolved dates and
  verified every quote against the transcript.

Keeping them separate is what lets the analysis service drop or downgrade items
without the LLM getting a say in it.
"""

from __future__ import annotations

import re

import datetime as dt
from enum import StrEnum

from typing import Any

from pydantic import BaseModel, Field, field_validator, model_validator

from app.models.domain import StoredModel


class SpeechAct(StrEnum):
    """Why an utterance matters. The distinction the product is built on.

    COMMITMENT  "I'll send the report."      -> the speaker took it on
    ASSIGNMENT  "You should send it."        -> directed at someone else
    SUGGESTION  "Maybe we should send it."   -> floated, not agreed
    DECISION    "We're going with option B." -> a settled choice
    REQUIREMENT "We need to send it."        -> must happen, owner may be unknown
    QUESTION    "Should we send it?"         -> open question
    DISCUSSION  anything else worth keeping
    """

    COMMITMENT = "commitment"
    ASSIGNMENT = "assignment"
    SUGGESTION = "suggestion"
    DECISION = "decision"
    REQUIREMENT = "requirement"
    QUESTION = "question"
    DISCUSSION = "discussion"


#: Acts that should become a task/action proposal. A suggestion or an open
#: question must not silently turn into someone's to-do.
ACTIONABLE_ACTS = frozenset(
    {SpeechAct.COMMITMENT, SpeechAct.ASSIGNMENT, SpeechAct.REQUIREMENT}
)


class DateResolution(StrEnum):
    CONFIDENT = "confident"  # unambiguous, safe to put on a calendar
    AMBIGUOUS = "ambiguous"  # a date was implied but not pinned down -> ask
    NONE = "none"  # no date mentioned, or unparseable


#: Owner sentinels. `UNKNOWN` is a first-class, expected answer: inventing an
#: owner is worse than admitting we don't know.
OWNER_UNKNOWN = "unknown"
OWNER_GROUP = "group"

#: "Whoever was speaking took this on."
#:
#: The prompt tells the model that a commitment's owner is the speaker, and
#: the model cannot obey it: the transcript has no speaker labels. Without
#: a word for this it answered "unknown", and 83% of real tasks ended up
#: with no owner at all on a product about who committed to what.
#:
#: It is NOT an owner. It is a question with a known shape, resolved
#: against who was in the conversation by `services/attribution`.
OWNER_SELF = "self"


class DueDate(BaseModel):
    # `dt.date` / `dt.time` are qualified because the field names shadow the
    # bare type names inside this class body.
    raw: str | None = None
    date: dt.date | None = None
    time: dt.time | None = None
    resolution: DateResolution = DateResolution.NONE

    @property
    def needs_clarification(self) -> bool:
        return self.resolution is DateResolution.AMBIGUOUS


#: Strings that look like a name and are not one.
#:
#: "Speaker" is the one that reached production: three tasks in the
#: real store are owned by somebody called Speaker, and the people
#: index was ready to make them a person with a relationship history.
#: It is a diarization label leaking out of the transcript, and an
#: owner the user can never recognise is worse than no owner - "no
#: owner" is honest, "Speaker" is a fictional colleague.
NOT_A_NAME = frozenset(
    {
        "",
        "none",
        "null",
        "n/a",
        "?",
        "unknown",
        "unknown speaker",
        "participant",
        "someone",
        "somebody",
        "anyone",
        "person",
    }
)

#: ...and the ones that really mean "all of us". Recorded as GROUP
#: rather than UNKNOWN, because "we agreed" is a known owner: everyone.
MEANS_GROUP = frozenset(
    {"we", "us", "everyone", "everybody", "all of us", "team", "both"}
)

#: ...and the ones that mean "whoever was talking".
#:
#: "Speaker" is here rather than in NOT_A_NAME, which is a correction. It
#: reached the real store as the owner of three tasks and looked like a
#: diarization label leaking out of the transcript. It was not: all three
#: were first-person commitments in solo recordings, and the model was
#: reaching for exactly the concept OWNER_SELF now names. Reading it as
#: "nobody" threw away the one thing the model had got right.
#:
#: A NUMBERED speaker is different and stays unknown: "speaker 1" really
#: is a diarization artifact and says nothing about who.
MEANS_SELF = frozenset(
    {"speaker", "the speaker", "me", "myself", "i", "self", "user", "the user"}
)

NUMBERED_SPEAKER = re.compile(r"^speaker[\s_-]*\d+$")


def is_placeholder_name(value: str) -> bool:
    """A word a model writes when it has no name to give.

    "Who said it? Me / User / Unknown" reached a real task list: the model
    listed "User" as a participant, and every participant is offered as a
    possible speaker.
    """
    folded = (value or "").strip().casefold()
    return (
        folded in NOT_A_NAME
        or folded in MEANS_SELF
        or folded in MEANS_GROUP
        or bool(NUMBERED_SPEAKER.match(folded))
    )



class _NullMeansDefault(BaseModel):
    """A model's `null` means "nothing here", not "reject everything".

    Smaller models (gpt-oss-20b, seen 2026-12-16) write `"projects": null`
    for an empty list. Rejecting that threw away a whole conversation's
    analysis over a field with nothing in it. Dropping the key lets the
    field's default apply; a field with no default is still required, so
    nothing that matters is let through.
    """

    @model_validator(mode="before")
    @classmethod
    def _drop_nulls(cls, data: Any) -> Any:
        if isinstance(data, dict):
            return {k: v for k, v in data.items() if v is not None}
        return data


class RawItem(_NullMeansDefault):
    """One extracted item, exactly as the LLM returns it."""

    title: str = Field(description="Short imperative phrase")
    act: SpeechAct
    owner: str = Field(
        default=OWNER_UNKNOWN,
        description="Person's name, or 'unknown', or 'group'",
    )
    source_quote: str = Field(description="Verbatim span from the transcript")
    due_raw: str | None = Field(
        default=None, description="Verbatim time phrase, e.g. 'by Friday'"
    )
    project: str | None = None
    confidence: float = Field(default=0.5, ge=0.0, le=1.0)
    supersedes: str | None = Field(
        default=None,
        description=(
            "If this item CHANGES something agreed earlier, a short "
            "description of that earlier thing. Memory uses it to link the "
            "old and new versions instead of silently replacing one."
        ),
    )

    @field_validator("act", mode="before")
    @classmethod
    def unknown_act_is_discussion(cls, value: Any) -> Any:
        """A label outside the list costs that item its label, not the whole
        conversation its tasks. Discussion is the act that claims nothing."""
        if isinstance(value, str):
            value = value.strip().lower()
            if value not in {act.value for act in SpeechAct}:
                return SpeechAct.DISCUSSION
        return value

    @field_validator("title", "source_quote")
    @classmethod
    def not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        return value.strip()

    @field_validator("owner")
    @classmethod
    def normalise_owner(cls, value: str) -> str:
        cleaned = (value or "").strip()
        folded = cleaned.casefold()
        if folded in NOT_A_NAME or NUMBERED_SPEAKER.match(folded):
            return OWNER_UNKNOWN
        if folded in MEANS_GROUP:
            return OWNER_GROUP
        if folded in MEANS_SELF:
            return OWNER_SELF
        return cleaned


class RawParticipant(_NullMeansDefault):
    name: str
    speaking: bool = Field(
        default=True,
        description="False if only mentioned, not present in the conversation",
    )

    @field_validator("name")
    @classmethod
    def not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("must not be blank")
        return value.strip()


#: What kind of recording this was. "learning" is a lecture, class, talk,
#: podcast or video the user listened to: it holds knowledge, rarely tasks.
RECORDING_KINDS = ("conversation", "meeting", "learning")


class RawNote(_NullMeansDefault):
    """One topic of the recording, as short points the user can skim."""

    heading: str
    points: list[str] = Field(default_factory=list)
    quote: str = ""


class RawAnalysis(_NullMeansDefault):
    """The LLM's output contract. Extra fields are rejected, not ignored."""

    model_config = {"extra": "forbid"}

    title: str = Field(default="", description="Short conversation title")
    summary: str = Field(default="")
    participants: list[RawParticipant] = Field(default_factory=list)
    projects: list[str] = Field(default_factory=list)
    topics: list[str] = Field(default_factory=list)
    items: list[RawItem] = Field(default_factory=list)
    #: Verbatim spans the model judged to be non-conversational audio - a TV,
    #: an advert, a bystander at the next table. Recorded rather than deleted
    #: (see `DroppedItem`), so that over-suppression is visible instead of
    #: silent. Prompt rule 13 governs what belongs here.
    media_quotes: list[str] = Field(default_factory=list)
    kind: str = "conversation"
    notes: list[RawNote] = Field(default_factory=list)

    @field_validator("kind")
    @classmethod
    def known_kind(cls, value: str) -> str:
        folded = (value or "").strip().casefold()
        return folded if folded in RECORDING_KINDS else "conversation"


class AnalysisItem(BaseModel):
    """A stored item: dates resolved, quote verified."""

    title: str
    act: SpeechAct
    owner: str
    source_quote: str
    due: DueDate = Field(default_factory=DueDate)
    project: str | None = None
    confidence: float = 0.5
    #: What earlier commitment this one changes, if any. Drives conflict
    #: detection in memory when the wording differs from the original.
    supersedes: str | None = None

    # --- whose it is, decided by `services/attribution.py`, not the model ---

    #: What the model wrote ("self" = whoever was speaking), kept so the
    #: decision can be made again when the user corrects who spoke a line.
    raw_owner: str | None = None
    owner_evidence: str | None = None
    owner_candidates: list[str] = Field(default_factory=list)
    #: The voice tag of the line: "You", a name, "Speaker 2", or None.
    said_by: str | None = None

    @property
    def is_actionable(self) -> bool:
        return self.act in ACTIONABLE_ACTS

    @property
    def needs_clarification(self) -> bool:
        return self.due.needs_clarification


class Participant(BaseModel):
    name: str
    speaking: bool = True


class Note(BaseModel):
    """A stored note: a heading, short points, and a quote proven to be in
    the transcript (empty when the model's quote could not be found)."""

    heading: str
    points: list[str] = Field(default_factory=list)
    quote: str = ""


class DroppedItem(BaseModel):
    """An item the LLM produced that we refused to store, and why.

    Kept so prompt regressions are visible instead of silent.
    """

    title: str
    reason: str
    source_quote: str | None = None


class ConversationAnalysis(StoredModel):
    """Stored analysis. `id` is the session id: one analysis per session."""

    session_id: str
    title: str = ""
    summary: str = ""
    participants: list[Participant] = Field(default_factory=list)
    projects: list[str] = Field(default_factory=list)
    topics: list[str] = Field(default_factory=list)
    items: list[AnalysisItem] = Field(default_factory=list)
    kind: str = "conversation"
    notes: list[Note] = Field(default_factory=list)

    dropped: list[DroppedItem] = Field(default_factory=list)
    degraded: bool = False
    degraded_reason: str | None = None

    provider: str = "unknown"
    model: str = "unknown"
    repair_attempted: bool = False

    @field_validator("participants")
    @classmethod
    def real_names_only(cls, value: list[Participant]) -> list[Participant]:
        """On the stored model, so conversations saved earlier are cleaned
        when they are read."""
        return [p for p in value if not is_placeholder_name(p.name)]

    @property
    def actionable_items(self) -> list[AnalysisItem]:
        return [item for item in self.items if item.is_actionable]
