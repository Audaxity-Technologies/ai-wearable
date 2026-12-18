"""Your day as a ring: what was recorded, when, where and with whom.

## Why this is a separate shape and not a session list

The conversation list answers "what did I record". It cannot answer "how did
my day go", because the thing the user is actually asking about is the
*shape* of the day - the gaps as much as the recordings, the walk from the
office to the cafe, the hour that is missing because the phone was in a
pocket.

So this layer is built around two claims that a session list cannot make:

**Coverage is drawn from segments, not sessions.** A session says "I started
at 09:12 and ran four hours". The segments say which of those four hours
actually produced audio. Quiet segments are discarded on the phone and never
arrive, so a gap between segments is a real gap - and a ring that filled it
in would be the app claiming coverage it does not have, which is the same
failure as inventing a fact.

**An arc breaks when the place changes.** `Segment.place` exists precisely
because people walk from one place to another mid-conversation. Drawing one
arc per session would average that away and make "what time of day was I at
the office" unanswerable, which is most of the point.

## Density is speech, not loudness

`density` is the share of an arc's wall-clock time covered by transcribed
utterances. It is the honest version of "how much was going on": a long
recording of a quiet room reads thin, a dense argument reads thick. It is
NOT a confidence score and not a measure of importance.

## Local minutes, and the one day that is not 1440 minutes long

Everything is expressed as minutes from local midnight, because that is what
a dial draws. On a DST transition the local day is 23 or 25 hours; values are
clamped to [0, 1440], which squashes or stretches one hour a year rather than
drawing an arc off the edge of the ring. India, where this is being built,
has no DST.
"""

from __future__ import annotations

import datetime as dt

from pydantic import BaseModel, Field

from app.models.status import SessionStatus

#: Minutes in a drawn day. A DST day really has 1380 or 1500; see module docs.
MINUTES_IN_DAY = 1440


class DayMoment(BaseModel):
    """One sentence, placed on the dial.

    Carries its own id so a tap lands on the sentence rather than the top of
    the conversation - the same rule the chat citations follow.
    """

    utterance_id: str
    at_min: float
    text: str
    act: str | None = None


class DayArc(BaseModel):
    """One continuous stretch of recording at one place.

    Not one per session: a session that moved from the office to a cafe is
    two arcs, because "where was I at four" is the question being asked.
    """

    session_id: str
    start_min: float
    end_min: float

    #: True when this stretch began before local midnight or ran past it. The
    #: arc is clipped to the day, and these say so rather than letting a
    #: truncated arc read as a conversation that stopped at midnight.
    continues_before: bool = False
    continues_after: bool = False

    status: SessionStatus
    title: str | None = None

    #: `None` whenever place capture was off or the device had no fix. Never
    #: inferred from a neighbouring arc.
    place_name: str | None = None
    #: Stable identity for that place, which is what the arc was split on.
    #: The UI colours by this rather than by `place_name`, because every
    #: un-geocoded fix shares the name "an unnamed place" while being a
    #: different place - colouring by the name would paint the whole day one
    #: colour and imply it was spent in one spot.
    place_key: str = ""
    #: Seconds of this arc covered by a segment that actually had a fix.
    #: A stretch whose place was established by one reading at the start and
    #: then lost is not the same claim as one with a fix throughout, and the
    #: UI qualifies the label when this is a small share of `wall_s`.
    place_known_s: float = 0.0

    #: Who was in the conversation, as the user labelled it. Present people
    #: only; `mentioned` is kept apart because they were not in the room.
    people: list[str] = Field(default_factory=list)
    mentioned: list[str] = Field(default_factory=list)

    #: Seconds of wall clock, and seconds of that covered by speech.
    wall_s: float = 0.0
    talk_s: float = 0.0
    #: talk_s / wall_s, clamped to 1. Drawn as thickness.
    density: float = 0.0

    utterance_count: int = 0
    #: Speech acts found in this stretch, by name, highest grain first.
    act_counts: dict[str, int] = Field(default_factory=dict)

    #: A few sentences that say what was going on here. Actionable ones
    #: first, because a commitment is what the user came looking for.
    highlights: list[DayMoment] = Field(default_factory=list)


class DayPlace(BaseModel):
    """Somewhere the day was spent, with how long."""

    #: Normalised, for matching. `name` is what the user reads.
    key: str
    name: str
    minutes: float
    arc_count: int = 0


class DayPerson(BaseModel):
    """Someone the day was spent with."""

    person_id: str
    name: str
    minutes: float
    arc_count: int = 0
    #: False when they were only talked about, never in the room.
    present: bool = True


class DayPlan(BaseModel):
    """Something that was lined up for this day.

    The forward half of the dial. A commitment with a time is drawn on the
    same ring as the recordings, which is what makes a proactive alarm
    legible instead of a notification that appeared from nowhere.
    """

    task_id: str
    title: str
    #: `None` for a commitment due on this day with no time of day. Those
    #: cannot be placed on a dial and are listed beside it instead.
    at_min: float | None = None
    owner: str | None = None
    #: False when the date was extracted but not resolved confidently. An
    #: ambiguous time is shown as ambiguous, never quietly placed.
    confident: bool = True
    done: bool = False


class DayRing(BaseModel):
    """Everything needed to draw one day."""

    date: dt.date
    tz: str
    is_today: bool = False
    #: Minutes from local midnight, only when `is_today`.
    now_min: float | None = None

    arcs: list[DayArc] = Field(default_factory=list)
    places: list[DayPlace] = Field(default_factory=list)
    people: list[DayPerson] = Field(default_factory=list)
    plans: list[DayPlan] = Field(default_factory=list)

    #: Seconds of audio actually recorded, and of speech within it. These are
    #: the two numbers that tell the user whether to trust the ring at all.
    recorded_s: float = 0.0
    talk_s: float = 0.0
    session_count: int = 0

    #: Local minutes of the first and last recording. `None` for an empty
    #: day, which is a first-class case: most days will be empty at first,
    #: and an empty ring must look deliberately empty rather than broken.
    first_min: float | None = None
    last_min: float | None = None


class DaySummary(BaseModel):
    """One day in the date strip. Enough to show whether it is worth opening."""

    date: dt.date
    recorded_s: float = 0.0
    talk_s: float = 0.0
    session_count: int = 0
    place_names: list[str] = Field(default_factory=list)


class DaySummaryList(BaseModel):
    days: list[DaySummary] = Field(default_factory=list)


# --- what actually happened ----------------------------------------------
#
# `DaySummary` answers "was this day worth opening" with seconds and places.
# It cannot answer "what happened", which is the question people actually
# ask about yesterday. These carry content rather than coverage.


class RecapMoment(BaseModel):
    """One thing that happened, with the words that justify it.

    `quote` is not decoration. Every other surface in this app shows why it
    believes something, and a recap is the surface most likely to be read
    quickly and trusted - which is exactly where an unsupported claim does
    the most damage.
    """

    session_id: str
    when: dt.datetime
    title: str
    owner: str = ""
    act: str = ""
    quote: str = ""
    #: Set only when the item carried a real date.
    due: dt.date | None = None


class DayRecap(BaseModel):
    """A day in content, not coverage."""

    date: dt.date
    tz: str

    conversations: int = 0
    people: list[str] = Field(default_factory=list)
    places: list[str] = Field(default_factory=list)
    recorded_s: float = 0.0
    talk_s: float = 0.0

    #: What the owner took on.
    commitments: list[RecapMoment] = Field(default_factory=list)
    #: What somebody else said they would do. Not the user's promise.
    promised: list[RecapMoment] = Field(default_factory=list)
    #: What was settled.
    decisions: list[RecapMoment] = Field(default_factory=list)
    #: What someone else was asked for.
    asks: list[RecapMoment] = Field(default_factory=list)

    #: Tasks opened that day and still open now. Named rather than counted,
    #: because "3 still open" is not something anyone can act on.
    still_open: list[str] = Field(default_factory=list)

    @property
    def nothing_happened(self) -> bool:
        """True when there is nothing worth sending.

        A recap that arrives every morning saying "no conversations" trains
        people to swipe it away, and takes the useful ones with it.
        """
        return not (
            self.commitments
            or self.promised
            or self.decisions
            or self.asks
            or self.still_open
        )


# --- the Lifeline ------------------------------------------------------------
#
# One day as a growing line: a trunk of time, and a branch per conversation.
# Built from the same arcs as the ring, so the two views cannot disagree.


class LifelineItem(BaseModel):
    """Something said in a branch that is worth a node on it."""

    act: str
    title: str
    quote: str
    owner: str = ""


class LifelineBranch(BaseModel):
    session_id: str
    title: str | None = None
    start: dt.datetime
    end: dt.datetime
    #: Still being recorded: the branch is drawn growing.
    live: bool = False
    status: str
    people: list[str] = Field(default_factory=list)
    place: str | None = None
    talk_s: float = 0.0
    items: list[LifelineItem] = Field(default_factory=list)


class LifelineGap(BaseModel):
    """A stretch between branches with nothing recorded. Drawn, never hidden."""

    start: dt.datetime
    end: dt.datetime


class LifelineDay(BaseModel):
    date: dt.date
    tz: str
    is_today: bool
    now: dt.datetime | None = None
    branches: list[LifelineBranch] = Field(default_factory=list)
    gaps: list[LifelineGap] = Field(default_factory=list)
    talks: int = 0
    talk_s: float = 0.0
    promises: int = 0
    decisions: int = 0
    asks: int = 0
    people: list[str] = Field(default_factory=list)


class LifeDay(BaseModel):
    """One day in the Life view or the calendar: is anything there, and how much."""

    date: dt.date
    talks: int = 0
    talk_s: float = 0.0
    promises: int = 0


class LifeSpan(BaseModel):
    """Every day from the first recording to today, oldest first."""

    first: dt.date | None = None
    days: list[LifeDay] = Field(default_factory=list)
