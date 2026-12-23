"""Who used the app on which day, and how disappointed they would be without it.

Two numbers the product is judged by (docs/STAGES.md, "What we measure"):

- **Retention at 1, 7 and 30 days.** One row per person per day they used
  the app: `activity_days`, id `"<date>:<user_id>"`. "Used" means any signed-in
  request except the background check for notices, which runs with the app
  closed and would make every day look active.
- **"How would you feel if you could no longer use Audaxity?"** The usual
  product-market-fit question; 40% "very disappointed" is the bar.
  `survey_answers`, one per person, replaced if they answer again.

Both are stored unencrypted on purpose, so they can be counted with SQL:
they hold a date, an id and a fixed choice, never anything said.
"""

from __future__ import annotations

import datetime as dt
from enum import StrEnum

from pydantic import BaseModel, Field

from app.core.logging import get_logger, log_event

logger = get_logger(__name__)

#: Paths that do not mean a person used the app.
_PASSIVE = ("/v1/notices", "/v1/health", "/v1/auth")


class ActivityDay(BaseModel):
    id: str
    user_id: str
    day: str


class Disappointment(StrEnum):
    VERY = "very"
    SOMEWHAT = "somewhat"
    NOT = "not"


class SurveyAnswer(BaseModel):
    id: str  # the user id: one answer per person
    user_id: str
    answer: Disappointment
    answered_at: dt.datetime = Field(default_factory=lambda: dt.datetime.now(dt.UTC))
    #: Days since the account was created, when it was answered.
    days_in: int | None = None


class ActivityLog:
    def __init__(self, days_repo, answers_repo) -> None:
        self._days = days_repo
        self._answers = answers_repo
        self._seen: set[str] = set()

    async def touch(self, user_id: str, path: str = "") -> None:
        """Note that this person used the app today. Never raises."""
        if not user_id or path.startswith(_PASSIVE):
            return
        today = dt.datetime.now(dt.UTC).date().isoformat()
        key = f"{today}:{user_id}"
        if key in self._seen:
            return
        self._seen.add(key)
        if len(self._seen) > 10_000:
            self._seen = {key}
        try:
            await self._days.add_if_absent(ActivityDay(id=key, user_id=user_id, day=today))
        except Exception as exc:  # noqa: BLE001 - counting must not fail a request
            log_event(logger, "activity.touch_failed", error=str(exc)[:200])

    async def answer(
        self, user_id: str, answer: Disappointment, *, days_in: int | None
    ) -> SurveyAnswer:
        saved = SurveyAnswer(id=user_id, user_id=user_id, answer=answer, days_in=days_in)
        await self._answers.put(saved)
        return saved

    async def answered(self, user_id: str) -> SurveyAnswer | None:
        return await self._answers.get(user_id)

    async def active_days(self, user_id: str) -> int:
        return await self._days.count(user_id=user_id)
