"""Asking "did it happen?" — the state a loop needs that a task cannot hold.

Adopted from Omi (`backend/utils/open_loops/`, MIT), whose loop store is three
PRs of production hardening on the same feature. See
docs/OMI_ADOPTION_PLAN.md §C.

## What is already the task's job

Their loops are extracted separately from their action items and then matched
back by token overlap, which is why their store carries a stable `who + what +
kind` key, Jaccard thresholds and a duplicate merge. Ours do not need any of
it: `services/loops.py` is a projection over open tasks, so the task *is* the
loop and its id is the stable key. Whether the work is done is the task's
`status`; how often it has been mentioned is its `source_session_ids`.

## What no task can hold

Whether we have already asked, and what the person said when we did. A task
that is still open tells you nothing about whether the user has seen it three
times and does not want to be asked a fourth. That is this model.

    PENDING   never asked, or asked and answered neither way
    SNOOZED   "remind me" - ask again after the snooze, not before
    DROPPED   "stop asking" - terminal

`DONE` is deliberately absent. "It happened" is a fact about the work, and it
belongs on the task where the rest of the app can see it; duplicating it here
would create two answers to one question.
"""

from __future__ import annotations

import datetime as dt
from enum import StrEnum

from pydantic import BaseModel, Field

from app.models.domain import StoredModel
from app.services.loops import LoopSide


class ReviewState(StrEnum):
    PENDING = "pending"
    SNOOZED = "snoozed"
    DROPPED = "dropped"

    @property
    def is_terminal(self) -> bool:
        """A dropped loop is not asked about again.

        Terminal protection is the rule most easily lost: a later
        conversation mentioning the same work must not quietly revive a
        question the user has already dismissed. It can only reopen after a
        re-mention *and* a cooling-off period — see
        `services/review.REMENTION_COOLDOWN_DAYS`.
        """
        return self is ReviewState.DROPPED


class LoopReview(StoredModel):
    """What has been asked about one loop, and what came back."""

    user_id: str

    #: The loop's identity: the open task it projects from. One review per
    #: task, so answering twice updates rather than accumulates.
    task_id: str

    state: ReviewState = ReviewState.PENDING

    #: When the card was last put to the user. The re-ask cooldown is
    #: measured from here, not from the loop's own activity.
    last_asked_at: dt.datetime | None = None
    asked_count: int = 0

    #: Set by "remind me". Until then the loop is not offered.
    snoozed_until: dt.datetime | None = None

    #: Set by "stop asking", with the loop's activity at that moment, so a
    #: genuine re-mention afterwards is distinguishable from the same stale
    #: row coming round again.
    dropped_at: dt.datetime | None = None
    dropped_at_mentions: int = 0


class ReviewAnswer(StrEnum):
    """What the user can say to a card. Three answers, no free text."""

    #: It happened. Completes the task.
    DONE = "done"
    #: Not yet — ask me again later.
    REMIND = "remind"
    #: Stop asking about this.
    DROP = "drop"


class ReviewCard(BaseModel):
    """One question, self-contained.

    Their rule, kept verbatim because it is right: a card "must be
    self-contained: names who and what in recognizable words, says which
    conversation and weekday it came from, and why now". Ours adds nothing a
    model inferred — every field below is a restatement of something stored,
    which is what keeps relationship, medical and legal inference out by
    construction rather than by instruction.
    """

    task_id: str
    #: The question itself, in the user's own terms.
    question: str
    #: Where it came from and why it is being asked now.
    context: str
    side: LoopSide
    counterparty: str | None = None
    project: str | None = None
    due_date: dt.date | None = None

    #: Why this one earned a slot today. Scored, so the ranking is auditable.
    value: int = 0
    #: The individual reasons, for the client and for debugging.
    reasons: list[str] = Field(default_factory=list)

    #: How many times this has already been asked.
    asked_count: int = 0


class ReviewQueue(BaseModel):
    """Today's cards, and what was held back."""

    cards: list[ReviewCard] = Field(default_factory=list)

    #: Loops that were eligible but did not fit the day's slots. Reported so
    #: a quiet day is distinguishable from a full one.
    held_back: int = 0

    #: Why loops were refused, by reason. Counts only — a queue that silently
    #: shows nothing is indistinguishable from one that is broken.
    refusals: dict[str, int] = Field(default_factory=dict)
