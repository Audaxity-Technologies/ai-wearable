"""Experiences: a decision, what came of it, and what was learnt.

The unit the advisor answers from ("last time you paid upfront, the video
came two weeks late"). No single conversation holds one: the decision is said
in February, the outcome in March, in other words. See
`docs/PERSONAL_ASSISTANT_MEMORY.md` for the measurements behind its shape.

## Evidence is lines, never prose

Every claim an experience makes points at transcript lines, and the text of
those lines is copied from the utterance index - not written by the model.
The first generated set put a lesson in the mouth of a conversation it did
not cite, and turned "seven ninety nine" into "Rs 7.99". So the model chooses
*which* lines; it never writes them. A lesson the person actually said is
stored as their words.
"""

from __future__ import annotations

import datetime as dt
from enum import StrEnum

from pydantic import BaseModel, Field

from app.models.domain import StoredModel
from app.models.memory import MemoryBasis


class ExperienceStatus(StrEnum):
    #: Decided, outcome not yet heard. The assistant can follow up.
    OPEN = "open"
    #: The outcome was said in some conversation and is cited.
    RESOLVED = "resolved"


class Evidence(BaseModel):
    """One spoken line, verbatim, with where and when it was said."""

    session_id: str
    utterance_id: str
    text: str
    said_at: dt.datetime
    #: Typed to the assistant, not said aloud. `session_id` is then the chat
    #: thread, which is not a conversation that can be opened.
    typed: bool = False


class Experience(StoredModel):
    user_id: str

    #: The model's short framing of the situation. Prose, so never trusted
    #: for a number: see `flags`.
    situation: str = ""
    decision: str
    outcome: str = ""
    #: The person's own words when `lesson_said`; otherwise a conclusion the
    #: cited outcome directly supports, and labelled as inferred wherever
    #: it is shown.
    lesson: str = ""
    lesson_said: bool = False

    decision_evidence: list[Evidence] = Field(default_factory=list)
    outcome_evidence: list[Evidence] = Field(default_factory=list)
    lesson_evidence: list[Evidence] = Field(default_factory=list)

    status: ExperienceStatus = ExperienceStatus.OPEN
    #: Proposed until the user confirms it. Rejecting retires it, and recent
    #: rejections are shown to the next pass so it is not proposed again.
    basis: MemoryBasis = MemoryBasis.PROPOSED
    retired_reason: str | None = None

    #: Earlier experiences whose lesson this decision applied ("no agency
    #: this time - remember FrameWorks"). The link that lets the assistant
    #: say a lesson held, or did not.
    applies: list[str] = Field(default_factory=list)

    #: What verification changed, so a reader can see the record was
    #: corrected and why ("outcome: number not in cited lines, verbatim").
    flags: list[str] = Field(default_factory=list)

    @property
    def is_retired(self) -> bool:
        return self.retired_reason is not None

    @property
    def evidence(self) -> list[Evidence]:
        return [*self.decision_evidence, *self.outcome_evidence, *self.lesson_evidence]

    @property
    def source_session_ids(self) -> list[str]:
        return list(dict.fromkeys(e.session_id for e in self.evidence))

    @property
    def decided_at(self) -> dt.datetime | None:
        return min((e.said_at for e in self.decision_evidence), default=None)


class ConsolidationState(StoredModel):
    """Which conversations a user's consolidation has already read.

    `id` is the user id. Kept apart from the experiences so a pass that
    finds nothing still records that it looked.
    """

    processed: list[str] = Field(default_factory=list)
    last_run_at: dt.datetime | None = None


class ConsolidationReport(BaseModel):
    conversations_read: int = 0
    created: int = 0
    updated: int = 0
    #: Records the model proposed and verification threw away, by reason.
    rejected: dict[str, int] = Field(default_factory=dict)
    #: Fields replaced by verbatim lines because a number did not check out.
    numbers_corrected: int = 0
    errors: list[str] = Field(default_factory=list)
