"""What somebody has done with the app: totals, a year of days, milestones.

For the profile page and the card people share. Counted, never judged, and
two lines hold (docs/STAGES.md, "Lines we do not cross"):

- there is no streak. A missed day costs nothing, because a number that
  punishes a day off is guilt, and nothing here ever goes down on its own;
- there are only counts. No title, name, place or word of a conversation is
  in the answer, so a card made from it cannot give one away.

Conversations hidden by the privacy lock are left out, as everywhere else:
the repositories leave them out before this ever sees them.
"""

from __future__ import annotations

import asyncio
import datetime as dt
from collections import Counter
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

from app.core.time_utils import utc_now, validate_timezone
from app.models.actions import ActionStatus
from app.models.chat import TurnRole
from app.models.tasks import TaskStatus

#: The grid: this week and the 52 before it, whole weeks from a Monday.
WEEKS = 53

#: Fewer talks than this say nothing about when somebody talks.
RHYTHM_AFTER = 5

#: key, what it counts, how many, what it is called.
MILESTONES: tuple[tuple[str, str, int, str], ...] = (
    ("first_talk", "talks", 1, "First talk remembered"),
    ("first_done", "done", 1, "First promise kept"),
    ("first_question", "asked", 1, "First question asked"),
    ("ten_talks", "talks", 10, "10 talks remembered"),
    ("ten_done", "done", 10, "10 things done"),
    ("ten_hours", "hours", 10, "10 hours remembered"),
    ("thirty_days", "active_days", 30, "30 days with Audaxity"),
    ("fifty_talks", "talks", 50, "50 talks remembered"),
    ("fifty_done", "done", 50, "50 things done"),
    ("hundred_hours", "hours", 100, "100 hours remembered"),
    ("lakh_words", "words", 100_000, "1 lakh words remembered"),
)


class StandingDay(BaseModel):
    """One day something happened. Days with nothing are left out."""

    date: dt.date
    talks: int = 0
    done: int = 0
    approved: int = 0
    asked: int = 0

    @property
    def total(self) -> int:
        return self.talks + self.done + self.approved + self.asked


class Milestone(BaseModel):
    key: str
    #: What it counts; milestones that share it are steps of one thing.
    of: str
    title: str
    have: int
    need: int
    reached: bool


class Standing(BaseModel):
    display_name: str
    card_color: str
    since: dt.date
    #: Today where the person is, and the Monday the grid starts on.
    today: dt.date
    grid_from: dt.date

    talks: int = 0
    talk_s: float = 0.0
    words: int = 0
    people: int = 0
    #: Tasks finished.
    done: int = 0
    #: Suggestions approved.
    approved: int = 0
    asked: int = 0
    active_days: int = 0

    #: "morning", "afternoon", "evening" or "night"; None until it is known.
    talks_mostly: str | None = None
    days: list[StandingDay] = Field(default_factory=list)
    milestones: list[Milestone] = Field(default_factory=list)


def _part_of_day(hour: int) -> str:
    if 5 <= hour < 12:
        return "morning"
    if 12 <= hour < 17:
        return "afternoon"
    if 17 <= hour < 21:
        return "evening"
    return "night"


class StandingService:
    def __init__(self, *, sessions, tasks, actions, threads, people, activity) -> None:  # noqa: ANN001
        self._sessions = sessions
        self._tasks = tasks
        self._actions = actions
        self._threads = threads
        self._people = people
        self._activity = activity

    async def of(self, user, *, tz: str, now: dt.datetime | None = None) -> Standing:  # noqa: ANN001
        zone = ZoneInfo(validate_timezone(tz))
        today = (now or utc_now()).astimezone(zone).date()
        grid_from = today - dt.timedelta(days=today.weekday(), weeks=WEEKS - 1)
        sessions, tasks, actions, threads, people, active_days = await asyncio.gather(
            self._sessions.list(user_id=user.id),
            self._tasks.list(user_id=user.id),
            self._actions.list(user_id=user.id),
            self._threads.list(user_id=user.id),
            self._people.list(user_id=user.id),
            self._activity.active_days(user.id),
        )

        days: dict[dt.date, StandingDay] = {}

        def count(when: dt.datetime | None, what: str) -> None:
            if when is None:
                return
            day = when.astimezone(zone).date()
            if grid_from <= day <= today:
                row = days.setdefault(day, StandingDay(date=day))
                setattr(row, what, getattr(row, what) + 1)

        parts: Counter[str] = Counter()
        for session in sessions:
            count(session.started_at, "talks")
            parts[_part_of_day(session.started_at.astimezone(zone).hour)] += 1

        done = [t for t in tasks if t.status is TaskStatus.DONE]
        for task in done:
            count(task.completed_at, "done")

        # Approved is the person's decision; whether the phone or a calendar
        # then managed it is not theirs to answer for.
        approved = [
            a
            for a in actions
            if a.status not in (ActionStatus.PROPOSED, ActionStatus.REJECTED)
        ]
        for action in approved:
            count(action.decided_at, "approved")

        asked = [
            turn for thread in threads for turn in thread.turns if turn.role is TurnRole.USER
        ]
        for turn in asked:
            count(turn.created_at, "asked")

        started = min(
            [user.created_at, *(s.started_at for s in sessions)],
        ).astimezone(zone).date()
        found = Standing(
            display_name=user.display_name,
            card_color=user.card_color,
            since=min(started, today),
            today=today,
            grid_from=grid_from,
            talks=len(sessions),
            talk_s=round(sum(s.duration_s or 0.0 for s in sessions), 1),
            words=sum(len((s.transcript or "").split()) for s in sessions),
            people=sum(1 for p in people if not p.is_self),
            done=len(done),
            approved=len(approved),
            asked=len(asked),
            # Counting began after the first accounts did, so days with
            # something in them are never outnumbered.
            active_days=max(active_days, len(days)),
            talks_mostly=(
                parts.most_common(1)[0][0] if len(sessions) >= RHYTHM_AFTER else None
            ),
            days=[days[day] for day in sorted(days)],
        )
        have = {
            "talks": found.talks,
            "done": found.done,
            "asked": found.asked,
            "hours": int(found.talk_s // 3600),
            "active_days": found.active_days,
            "words": found.words,
        }
        found.milestones = [
            Milestone(
                key=key, of=what, title=title, have=min(have[what], need), need=need,
                reached=have[what] >= need,
            )
            for key, what, need, title in MILESTONES
        ]
        return found
