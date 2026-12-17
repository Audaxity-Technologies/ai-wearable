"""What the user thought of an answer or a draft, and what we took from it.

Two records, because they are two kinds of thing:

- `Feedback` is the event: thumbs up or down, for these reasons.
- `Preference` is the standing instruction it produced, which later prompts
  carry. The user sees every one and can remove it; nothing is learnt that
  cannot be read.

Neither stores the answer that was judged. An answer quotes conversations, and
a copy kept here would outlive the conversation when the user deletes it.
"""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field, field_validator

from app.models.domain import StoredModel

#: A preference is an instruction, not an essay.
MAX_NOTE_CHARS = 200


class FeedbackTarget(StrEnum):
    ANSWER = "answer"
    DRAFT = "draft"


class Rating(StrEnum):
    UP = "up"
    DOWN = "down"


class Reason(StrEnum):
    #: A report about correctness. Recorded, never turned into a preference:
    #: "be right" is not a style.
    WRONG = "wrong"
    TOO_LONG = "too_long"
    TOO_SHORT = "too_short"
    TOO_VAGUE = "too_vague"
    TOO_FORMAL = "too_formal"
    TOO_CASUAL = "too_casual"


class Feedback(StoredModel):
    user_id: str
    target: FeedbackTarget
    rating: Rating
    reasons: list[Reason] = Field(default_factory=list)
    #: The user's own words on what to do instead.
    note: str = ""
    #: The action a draft belongs to. Answers have no id of their own.
    target_id: str | None = None


class Preference(StoredModel):
    user_id: str
    #: What it applies to: how answers read, or how drafts are written.
    scope: FeedbackTarget
    #: What it is about ("length", "tone", "detail"), or "note" for the
    #: user's own words. One per key and scope: the newest replaces the last,
    #: so "too long" then "too short" does not leave both in force.
    key: str
    text: str
    feedback_id: str


class FeedbackRequest(BaseModel):
    #: Sent back to change a rating already given, instead of adding another.
    id: str | None = None
    target: FeedbackTarget
    rating: Rating
    reasons: list[Reason] = Field(default_factory=list, max_length=6)
    note: str = Field(default="", max_length=MAX_NOTE_CHARS)
    target_id: str | None = Field(default=None, max_length=100)

    @field_validator("note")
    @classmethod
    def _one_line(cls, value: str) -> str:
        return " ".join(value.split())


class FeedbackReceipt(BaseModel):
    id: str
    #: What this feedback changed, so the app can say so at once.
    learnt: list[Preference] = Field(default_factory=list)


class PreferenceList(BaseModel):
    preferences: list[Preference] = Field(default_factory=list)
