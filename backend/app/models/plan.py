"""A question about the user's own time, for the phone to answer."""

from __future__ import annotations

import datetime as dt

from pydantic import BaseModel


class PlanQuestion(BaseModel):
    date: dt.date
    #: More than one for "this week", or a bare "when am I free?".
    days: int = 1
    #: HH:MM. None is the whole day.
    time: str | None = None
    minutes: int | None = None
    #: english, hinglish or hindi: what to answer in.
    language: str = "english"
