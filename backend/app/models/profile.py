"""What the assistant knows about the person: their rhythms, and who they are.

Two layers, kept apart because they are known in different ways
(`docs/PERSONAL_ASSISTANT_MEMORY.md`, memory types):

- **Routines** are *procedural*: when, where and with whom conversations
  recur. Mined from timestamps, places and participants by arithmetic, with
  no model involved - a routine is a count anyone can check.
- **Profile lines** are *autobiographical*: how they decide, what matters to
  them, what they prefer. Written by a model, but only as P3 writes
  experiences: it cites labelled sources and the code verifies the citations.
  Omi's daily profile has no citations; every line here can be tapped
  through to the moment it rests on.

## What is kept, and for how long

A routine holds while the pattern holds, and is marked lapsed once it misses
twice its usual interval. A profile line holds while its evidence does; one
the person removes is retired, never deleted, and the same thing is never
written again (Omi's rule).
"""

from __future__ import annotations

import datetime as dt
from enum import StrEnum

from pydantic import Field

from app.models.domain import StoredModel
from app.models.experiences import Evidence
from app.models.memory import MemoryBasis


class RoutineStatus(StrEnum):
    #: Seen within twice its usual interval.
    ACTIVE = "active"
    #: Not seen for longer than that. Kept, not deleted: "you used to meet
    #: Manan on Mondays" is still true and still useful.
    LAPSED = "lapsed"


class Routine(StoredModel):
    user_id: str
    #: Stable identity across re-mining, so ids and the person's
    #: confirmation survive a nightly refresh.
    key: str
    #: Who and where, as they appear in the records.
    people: list[str] = Field(default_factory=list)
    place: str | None = None
    #: 0 = Monday. None when the day varies but the time does not.
    weekday: int | None = None
    #: Local hour, as a decimal (10.5 = half past ten). None if it varies.
    hour: float | None = None
    tz: str = "UTC"
    #: Median days between occurrences.
    cadence_days: float
    #: How many of the weeks it spans it happened in, 0..1.
    regularity: float
    occurrences: int
    first_seen: dt.datetime
    last_seen: dt.datetime
    next_expected: dt.datetime | None = None
    status: RoutineStatus = RoutineStatus.ACTIVE
    #: One sentence a person can read: "Mondays around 10:00 with Manan at
    #: V-Hub incubator, most weeks from January to August".
    description: str
    session_ids: list[str] = Field(default_factory=list)


class ProfileSection(StrEnum):
    """What is worth remembering about a person, in the order it is shown.

    Chosen from how psychology describes someone (goals, values, habits and
    the story they tell of their choices), leaving out what it takes a
    professional, or a guess, to say: no traits, no types, no diagnoses.
    See `docs/WHAT_TO_REMEMBER.md`.
    """

    DECISIONS = "decisions"
    DECIDING = "how you decide"
    VALUES = "what matters to you"
    GOALS = "what you want"
    LIKES = "what you like"
    DISLIKES = "what you don't like"
    HABITS = "habits"
    PREFERENCES = "preferences"
    PEOPLE = "people"
    WORK = "work"
    RHYTHMS = "rhythms"
    FACTS = "good to know"
    WORRIES = "on your mind"
    MOOD = "how you have been"


#: Feelings. Only ever what the person said they felt, and only for as long
#: as it is likely to be true: a bad week in March is not who someone is in
#: June. After this many days without hearing it again the line is deleted.
FEELINGS_KEPT_DAYS = {ProfileSection.WORRIES: 45, ProfileSection.MOOD: 21}


class ProfileLine(StoredModel):
    user_id: str
    section: ProfileSection
    #: The model's sentence. Prose, so never trusted for a figure: a figure
    #: not in the evidence keeps the line out.
    text: str
    #: Their own words, verbatim from the index, when the line is something
    #: they said rather than something the sources show.
    quote: str | None = None
    evidence: list[Evidence] = Field(default_factory=list)
    experience_ids: list[str] = Field(default_factory=list)
    routine_ids: list[str] = Field(default_factory=list)
    #: Distinct conversations behind it. One is "tentative": a single
    #: remark is not yet who someone is.
    support: int = 0
    basis: MemoryBasis = MemoryBasis.PROPOSED
    #: Set when retired: removed by the person, or superseded by a newer
    #: line. Retired lines are kept so they are never written again.
    retired_reason: str | None = None
    superseded_by: str | None = None
    #: Written by the person on their own page. Nothing overrules it.
    told: bool = False
    #: It rests on a talk where nobody else spoke, but the voice was not
    #: recognised: probably theirs, and shown as a question.
    unsure: bool = False

    @property
    def last_heard(self) -> dt.datetime:
        return max((e.said_at for e in self.evidence), default=self.updated_at)

    @property
    def is_retired(self) -> bool:
        return self.retired_reason is not None

    @property
    def tentative(self) -> bool:
        return self.support < 2

    @property
    def source_session_ids(self) -> list[str]:
        return list(dict.fromkeys(e.session_id for e in self.evidence))


class ProfileState(StoredModel):
    """Per user (id = user_id): what the last refresh saw, so a night with
    nothing new costs no model call."""

    fingerprint: str = ""
    #: False: the person asked for feelings not to be kept.
    feelings: bool = True
    last_run_at: dt.datetime | None = None
