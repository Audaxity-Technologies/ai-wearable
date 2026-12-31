"""Two things at once, as far as this server can see.

It sees tasks and what is waiting in Approvals. Meetings made elsewhere are in
the phone's calendar, which is not sent here, so the phone checks those itself.
The app draws the fuller picture (`mobile/src/plan/plan.ts`) by the same rules:
an unknown length is an hour, and one thing ending as another starts is fine.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Iterable, Sequence

from pydantic import BaseModel

from app.core.text import normalise
from app.core.time_utils import zone_of
from app.models.actions import Action, ActionType
from app.models.tasks import Task

GUESS_MIN = 60


class Span(BaseModel):
    title: str
    #: Milliseconds, which is what a phone's calendar counts in.
    start: int
    end: int

    def meets(self, other: Span) -> bool:
        return self.start < other.end and other.start < self.end


def _span(title: str, day: dt.date, at: dt.time, tz: str, minutes: int | None) -> Span:
    start = dt.datetime.combine(day, at, tzinfo=zone_of(tz))
    begin = round(start.timestamp() * 1000)
    return Span(title=title, start=begin, end=begin + (minutes or GUESS_MIN) * 60_000)


def of_task(task: Task) -> Span | None:
    if task.due_date is None or task.due_time is None or task.needs_clarification:
        return None
    return _span(task.title, task.due_date, task.due_time, task.tz, task.duration_min)


def of_action(action: Action) -> Span | None:
    """When a proposed action would be. None for a message, or no clear hour."""
    if action.type is ActionType.MESSAGE or action.needs_clarification:
        return None
    try:
        day = dt.date.fromisoformat(action.payload["date"])
        at = dt.time.fromisoformat(action.payload["time"])
    except (KeyError, ValueError):
        return None
    return _span(action.title, day, at, action.payload.get("tz") or "UTC", None)


def clash(
    actions: Iterable[Action], tasks: Sequence[Task]
) -> tuple[Action, Task] | None:
    """The first new thing that lands on something already there."""
    for action in actions:
        new = of_action(action)
        if new is None:
            continue
        for task in tasks:
            old = of_task(task)
            if (
                old is not None
                and task.id != action.task_id
                and normalise(task.title) != normalise(action.title)
                and new.meets(old)
            ):
                return action, task
    return None
