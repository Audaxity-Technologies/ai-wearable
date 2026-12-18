"""Things worth your attention that nobody asked about.

## Why this is one list and not five features

A stale promise, an unanswered ask, a commitment you keep rescheduling and
a person you have stopped talking to are four different queries and one
product: *here is what you would want to know if you had perfect recall of
your own week.* Shipping them as four screens would mean four things to
remember to open, which is four things nobody opens.

## The cap IS the feature

This codebase has already learned what happens without one. The approval
queue ran at roughly one card per minute of speech, 43% were rejected, and
the user cleared 34 of 36 tasks by hand. A queue nobody can finish is a
queue nobody reads, and it costs the items that mattered.

So noticings are **scored and capped**, not filtered. Every candidate is
ranked against every other, and only the top few survive - which means a
quiet week shows two things and a heavy week still shows a handful, rather
than one showing nothing and the other showing ninety.

`MAX_NOTICINGS` is a product decision, not a page size.

## Every noticing is a statement about our records

"You have not mentioned this since the 20th" is something we can actually
know. "You have forgotten this" is not, and nothing here says it. The
distinction matters because the user can check the first and can only
resent the second.
"""

from __future__ import annotations

import datetime as dt
from enum import StrEnum

from pydantic import BaseModel, Field

#: How many survive the ranking. Small on purpose: see the module docs.
MAX_NOTICINGS = 5


class NoticingKind(StrEnum):
    """What sort of thing was noticed. Drives the icon and the wording."""

    #: You took something on, it is still open, and nothing has mentioned
    #: it in a while.
    STALE_COMMITMENT = "stale_commitment"
    #: Yours, with a real date, arriving shortly.
    DUE_SOON = "due_soon"
    #: Somebody else took it on and it has gone quiet. The thing people
    #: are worst at chasing, because asking twice feels rude.
    UNANSWERED_ASK = "unanswered_ask"
    #: Keeps coming up, never gets done.
    DRIFTING = "drifting"
    #: Somebody you used to talk to regularly, and have not lately.
    GOING_QUIET = "going_quiet"


class Noticing(BaseModel):
    """One thing worth saying, with the evidence that justifies saying it."""

    kind: NoticingKind
    #: One line, in the second person, stating only what we can know.
    title: str
    #: The supporting fact, phrased as a record rather than a judgement.
    detail: str

    #: Ranking score. Returned so the ordering is inspectable rather than
    #: mysterious, and so a client can show the strongest differently.
    score: float = 0.0

    task_id: str | None = None
    person_id: str | None = None
    person_name: str | None = None

    #: Verbatim, always. Every claim here traces to something that was
    #: actually said, and a noticing with no evidence is not shown.
    quotes: list[str] = Field(default_factory=list)

    due_date: dt.date | None = None
    days_quiet: int = 0

    #: What the user could do about it, if anything. Never performed
    #: automatically: this layer notices, it does not act.
    suggestion: str = ""


class NoticingList(BaseModel):
    noticings: list[Noticing] = Field(default_factory=list)
    #: How many candidates there were before the cap, so the UI can say
    #: "and 12 more" rather than implying this is everything.
    considered: int = 0
    generated_at: dt.datetime | None = None


class DayLine(BaseModel):
    """One day in the week, for the little bar along the top."""

    date: dt.date
    recorded_s: float = 0.0
    talk_s: float = 0.0
    conversations: int = 0


class WeeklyReview(BaseModel):
    """Where the week actually went.

    Deliberately factual. It reports what was recorded and what was
    committed to; it does not score the user, grade their productivity or
    tell them how they are doing. A memory product that editorialises
    about your week is one you stop opening.
    """

    start: dt.date
    end: dt.date
    tz: str

    days: list[DayLine] = Field(default_factory=list)
    recorded_s: float = 0.0
    talk_s: float = 0.0
    conversations: int = 0
    days_with_anything: int = 0

    #: Commitments made during the week, and how they have gone.
    made: int = 0
    completed: int = 0
    still_open: int = 0
    overdue: int = 0

    people: list[str] = Field(default_factory=list)
    places: list[str] = Field(default_factory=list)
    busiest_day: dt.date | None = None

    #: Said plainly when coverage is poor, because every number above is
    #: only as good as what reached the server.
    caveat: str = ""


class PrepBrief(BaseModel):
    """Everything open with one person, before you see them again.

    The highest value per interruption of anything here, because it is
    pulled rather than pushed: the user asks for it at the moment it is
    useful, so it cannot be noise.
    """

    person_id: str
    name: str
    last_seen: dt.datetime | None = None
    conversations: int = 0

    #: What they took on, and what you did.
    they_owe: list[Noticing] = Field(default_factory=list)
    you_owe: list[Noticing] = Field(default_factory=list)
    together: list[Noticing] = Field(default_factory=list)

    #: The last few things actually said, most recent first.
    recent: list[str] = Field(default_factory=list)
