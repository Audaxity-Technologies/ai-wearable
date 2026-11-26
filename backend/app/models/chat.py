"""Multi-turn retrieval: what a thread remembers between questions.

A follow-up is not a new question. "What about Manav" is the previous
question with one dimension swapped, and `ResolvedQuestion` already
describes every dimension there is - people, a time range, a place, speech
acts, a text filter. So the conversational layer is a merge over a
structure that already exists, not a second retrieval system.

## Why the carried-over filter is part of the reply

In conversation people stop restating what they think is shared. By turn
four nobody repeats "about Pulkit, last week" - and if the system is still
quietly filtering on it, the user reads the answer as covering everything.
That is the system inventing scope on the user's behalf, which is the same
class of error as inventing a fact.

So every reply says exactly which filters are active and which of them the
user did not ask for this turn. The UI draws them as removable chips. It
is not decoration; it is the only thing standing between a narrowed search
and a user who believes they searched everything.
"""

from __future__ import annotations

import datetime as dt
from enum import StrEnum

from pydantic import BaseModel, Field

from app.models.ask import AnswerSource
from app.models.domain import StoredModel
from app.models.questions import Clarification, ResolvedQuestion


class TurnRole(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"


class FilterOrigin(StrEnum):
    """Where an active filter came from."""

    #: The user said it in this turn.
    SAID = "said"
    #: Carried over from an earlier turn in this thread.
    INHERITED = "inherited"


class ActiveFilter(BaseModel):
    """One dimension of the current search, and why it is applied.

    `dimension` is stable and machine-readable so the UI can offer to drop
    exactly this one; `label` is what the user reads.
    """

    dimension: str  # people | time | place | acts | text
    label: str
    origin: FilterOrigin
    #: What to send as `drop` to remove it.
    value: str = ""


class ChatTurn(StoredModel):
    """One message in a thread.

    An assistant turn keeps its resolved plan as well as its prose. The
    prose is a convenience; the plan and the evidence are the product, and
    keeping them together is what lets a later turn inherit from this one
    without re-parsing anything.
    """

    role: TurnRole
    text: str = ""
    resolved: ResolvedQuestion | None = None
    sources: list[AnswerSource] = Field(default_factory=list)
    filters: list[ActiveFilter] = Field(default_factory=list)
    clarification: Clarification | None = None
    #: Verbatim evidence, so a turn can be re-read without re-running it.
    utterances: list[dict] = Field(default_factory=list)
    total: int = 0
    #: Citations the model produced that pointed at nothing. Recorded
    #: rather than silently dropped, because a model that invents sources
    #: is worth noticing.
    dropped_citations: list[int] = Field(default_factory=list)


class ChatThread(StoredModel):
    """A conversation, and the filter it has narrowed to."""

    user_id: str
    title: str = ""
    turns: list[ChatTurn] = Field(default_factory=list)
    #: The plan the next follow-up inherits from. None once the thread is
    #: reset, or before anything has resolved.
    state: ResolvedQuestion | None = None

    @property
    def last_user_text(self) -> str:
        for turn in reversed(self.turns):
            if turn.role is TurnRole.USER:
                return turn.text
        return ""


class ChatRequest(BaseModel):
    text: str
    #: Omit to start a new thread.
    thread_id: str | None = None
    #: Dimensions to clear before answering, from a chip the user removed.
    drop: list[str] = Field(default_factory=list)
    #: Forget everything carried over and treat this as a fresh question.
    reset: bool = False

    #: An explicit time frame, set by the UI rather than parsed from words.
    #:
    #: The day ring lets the user drag an arc of the dial and ask about it.
    #: That gesture names a window far more precisely than any phrase could,
    #: and it must not have to survive a round trip through English: asking
    #: the parser to understand "between 14:05 and 16:40" to get back what
    #: the UI already knew exactly would be a needless place to lose.
    #:
    #: Both must be given, and together they REPLACE anything the text
    #: resolved to - so the chip reads as `said`, because the user did say
    #: it, with their thumb.
    since: dt.datetime | None = None
    until: dt.datetime | None = None
    #: What to write on the chip, e.g. "Tue 2-4pm". Generated from the
    #: window when absent.
    time_label: str | None = None


class ChatReply(BaseModel):
    thread_id: str
    turn: ChatTurn
    #: Returned so a client that lost its copy can redraw without a second
    #: request.
    title: str = ""
