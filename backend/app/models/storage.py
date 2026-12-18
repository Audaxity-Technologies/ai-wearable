"""What storage holds, and what removing some of it would do.

Deliberately plain numbers rather than a tidy "you are using 42%". There
is no quota here and no target; the user is being shown a fact so they can
decide, which means the fact has to be legible on its own.
"""

from __future__ import annotations

import datetime as dt

from pydantic import BaseModel, Field


class StorageReport(BaseModel):
    """How much audio is held and how old it is."""

    audio_bytes: int = 0
    audio_files: int = 0

    #: `None` when nothing is stored, which is a real state rather than a
    #: zero: a new account and an account whose audio was all purged look
    #: the same here and should.
    oldest_recording: dt.datetime | None = None
    newest_recording: dt.datetime | None = None

    #: How many bytes a purge at each cutoff would free, keyed by days as
    #: a string so it survives JSON unchanged. Answers the question the
    #: user actually has - "what could I free up?" - rather than
    #: describing the distribution and leaving them to work it out.
    freeable_bytes: dict[str, int] = Field(default_factory=dict)

    generated_at: dt.datetime | None = None


class PurgeRequest(BaseModel):
    #: Must be at least 1. Zero would delete the conversation currently
    #: being processed, which is not retention.
    older_than_days: int = Field(ge=1, le=3650)


class PurgeResult(BaseModel):
    segments_affected: int = 0
    bytes_freed: int = 0
    #: What "older than" resolved to, returned so the UI can say exactly
    #: what was removed rather than repeating the request back.
    cutoff: dt.datetime | None = None
