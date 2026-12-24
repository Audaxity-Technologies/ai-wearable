"""The privacy lock: what is stored about it, and what the app is told.

The login token says which account this is. It lasts a month and sits on the
phone, so it cannot also mean "the owner is holding the phone right now". The
lock is that second question, answered with a PIN or a fingerprint and good
for a short while. See docs/TRUST_AND_OWNERSHIP.md, section 4.
"""

from __future__ import annotations

import datetime as dt

from pydantic import BaseModel, Field

from app.models.domain import StoredModel

#: How long the app may sit in the background before it locks. The server
#: cannot see the background, so this is the app's to apply; the server's own
#: limits (`services/lock.py`) hold whatever the app does.
LOCK_AFTER_CHOICES = (0, 60, 300, 900)


class DeviceKey(BaseModel):
    """A phone's fingerprint-protected key. The public half only: it can
    check a signature and cannot make one."""

    device_id: str
    public_key: str
    added_at: dt.datetime


class LockEvent(BaseModel):
    at: dt.datetime
    #: "wrong_pin", "wrong_password", "wrong_fingerprint", "pin_off".
    what: str


class LockState(StoredModel):
    """One per account, `id` = user id."""

    user_id: str
    enabled: bool = False
    #: scrypt over the PIN mixed with a secret the database does not hold. A
    #: six-digit PIN has a million values, so a plain hash of one is only as
    #: safe as the file it is in.
    pin_hash: str | None = None
    after_seconds: int = 60
    keys: list[DeviceKey] = Field(default_factory=list)

    #: Raised to end every unlock at once: a new PIN, "lock everywhere".
    epoch: int = 0

    pin_failures: int = 0
    password_failures: int = 0
    wait_until: dt.datetime | None = None
    #: Too many wrong PINs. Only the account password helps now.
    pin_off: bool = False
    events: list[LockEvent] = Field(default_factory=list)


class LockStatus(BaseModel):
    enabled: bool
    #: Whether *this* request carried a live unlock.
    unlocked: bool
    after_seconds: int
    #: This phone's fingerprint has been set up.
    biometric: bool = False
    pin_off: bool = False
    wait_seconds: int = 0
    #: Wrong tries since the last time it was opened, to show the owner.
    failed_since: int = 0
    private_conversations: int = 0


class Unlocked(BaseModel):
    token: str
    expires_in: int
    #: Wrong tries before this one worked. The owner should know.
    failed_since: int = 0
    pin_off: bool = False
