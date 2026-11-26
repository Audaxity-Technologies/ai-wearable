"""Things you put into your memory, rather than said into it.

## Why this is not an utterance, and must never become one

The utterance index means one thing: WHAT WAS SAID. Every answer in this
product traces back to it, and the reason a citation can be trusted is
that nothing else is allowed in. A link someone sent you is not speech,
and filing it alongside speech would quietly break the one claim the
product makes.

So saved material lives apart, with its own timestamps and its own
provenance, and is labelled as saved wherever it appears next to something
spoken.

## Why this is not a `Memory` either

`Memory` holds extracted FACTS with bi-temporal validity - when we heard
something, and when it was true in the world. A shared article has neither:
there is nothing extracted, nothing claimed, and nothing to invalidate
later. Forcing it into that model would mean inventing a fact to hold it.

## Scope, stated plainly

Text and links only. An Android share carries text in an extra and files
as `content://` URIs, which need a content resolver, a copy, and storage
permissions - a different and much heavier feature. Shipping the text half
properly beats shipping both halves badly, and a file share that silently
saved nothing would be worse than one that says it cannot yet.
"""

from __future__ import annotations

import datetime as dt
import re
from enum import StrEnum

from pydantic import BaseModel, Field, field_validator

from app.core.time_utils import utc_now
from app.models.domain import StoredModel

#: Longest text accepted. Generous enough for a pasted article, small
#: enough that one share cannot fill the store.
MAX_TEXT = 20_000

#: Matched rather than parsed: a shared "look at this https://x.com/y"
#: is a link with a comment, and both halves are worth keeping.
_URL = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)


class SavedKind(StrEnum):
    #: The text contained a URL.
    LINK = "link"
    #: Plain text: a quote, a message, a note to self.
    TEXT = "text"


class SavedItem(StoredModel):
    """One thing shared or typed into memory."""

    user_id: str

    kind: SavedKind
    #: Exactly what arrived, unedited. The equivalent of a source quote:
    #: whatever is shown later must be traceable to this.
    text: str
    #: The first URL found in `text`, when there is one.
    url: str | None = None
    #: The sharing app's subject line, which for a browser is the page
    #: title. Often the only human-readable thing about a link.
    title: str | None = None

    #: Which app it came from, as Android reports it. Recorded because
    #: "that thing from WhatsApp" is how people actually search.
    source_app: str | None = None

    #: When the user saved it. Distinct from `created_at`, which is when
    #: the server wrote the row - they differ whenever a share was queued
    #: offline, and the user means the first one.
    saved_at: dt.datetime = Field(default_factory=utc_now)

    #: Anything the user added themselves before saving.
    note: str = ""

    @field_validator("text")
    @classmethod
    def not_blank(cls, value: str) -> str:
        cleaned = (value or "").strip()
        if not cleaned:
            raise ValueError("text must not be blank")
        return cleaned[:MAX_TEXT]

    @property
    def headline(self) -> str:
        """One line for a list. The title if there is one, else the text."""
        if self.title:
            return self.title.strip()
        first = self.text.strip().splitlines()[0] if self.text.strip() else ""
        return first[:120]


def find_url(text: str) -> str | None:
    match = _URL.search(text or "")
    if not match:
        return None
    # Trailing punctuation is almost always the sentence's, not the URL's.
    return match.group(0).rstrip(".,;:!?)”\"'")


def classify(text: str) -> SavedKind:
    return SavedKind.LINK if find_url(text) else SavedKind.TEXT


class SaveRequest(BaseModel):
    text: str
    title: str | None = None
    source_app: str | None = None
    note: str = ""
    #: When the user shared it, if the client knows. Lets a share queued
    #: offline land on the day it happened rather than the day it synced.
    saved_at: dt.datetime | None = None


class SavedItemResponse(BaseModel):
    id: str
    kind: SavedKind
    text: str
    url: str | None
    title: str | None
    source_app: str | None
    saved_at: dt.datetime
    note: str
    headline: str

    @classmethod
    def from_domain(cls, item: SavedItem) -> SavedItemResponse:
        return cls(
            id=item.id,
            kind=item.kind,
            text=item.text,
            url=item.url,
            title=item.title,
            source_app=item.source_app,
            saved_at=item.saved_at,
            note=item.note,
            headline=item.headline,
        )


class SavedItemList(BaseModel):
    items: list[SavedItemResponse] = Field(default_factory=list)
    total: int = 0
