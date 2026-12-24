"""Opening the privacy lock, and checking that it was opened.

Three ways in, each with one job:

    PIN          the everyday way, on any device
    fingerprint  the quick way: the phone signs a one-time question with a
                 key Android releases only for a real, strong biometric
    password     the way back, when the PIN is forgotten or switched off

A voice is not one of them and never will be: it can be recorded, and copied
from a few seconds of speech.

What opening gives is a token of its own, separate from the login token. It
lasts 30 minutes, is renewed while the app is in use, and never outlives 12
hours from the moment the owner last proved it was them.
"""

from __future__ import annotations

import asyncio
import base64
import datetime as dt
import hashlib
import hmac
import secrets
from collections import defaultdict
from dataclasses import dataclass

import jwt
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import load_der_public_key

from app.core.errors import AudaxityError, ConflictError, ValidationError
from app.core.logging import get_logger, log_event
from app.core.time_utils import utc_now
from app.models.lock import (
    LOCK_AFTER_CHOICES,
    DeviceKey,
    LockEvent,
    LockState,
    LockStatus,
    Unlocked,
)
from app.models.users import User, hash_password, verify_password
from app.repositories.base import Repository

logger = get_logger(__name__)

PURPOSE = "unlock"
PIN_DIGITS = 6
TOKEN_MINUTES = 30
#: However much the app is used, the owner proves it is them this often.
LONGEST = dt.timedelta(hours=12)
#: How recent that proof must be for the few things worth asking twice about.
FRESH = dt.timedelta(minutes=5)
#: And to go on reading a private conversation once it has been opened.
READING = dt.timedelta(minutes=15)
CHALLENGE_LASTS = dt.timedelta(minutes=2)
#: Seconds to wait after the nth wrong PIN in a row. The tenth turns the PIN
#: off, which is NIST's limit for a secret this short.
PIN_WAITS = {5: 30, 6: 60, 7: 300, 8: 900, 9: 1800}
PIN_LIMIT = 10
MAX_EVENTS = 20
MAX_KEYS = 5


class LockedError(AudaxityError):
    """Not 401: the app signs out on 401, and being locked is not that."""

    status_code = 423
    code = "locked"


class ConfirmError(AudaxityError):
    """Open, but this needs the PIN or fingerprint again, just now."""

    status_code = 423
    code = "confirm_unlock"


class WrongError(AudaxityError):
    status_code = 403
    code = "wrong_unlock"


class WaitError(AudaxityError):
    status_code = 429
    code = "unlock_wait"


@dataclass(frozen=True, slots=True)
class Unlock:
    """A checked unlock token."""

    proved_at: dt.datetime

    @property
    def fresh(self) -> bool:
        return utc_now() - self.proved_at <= FRESH

    @property
    def reading(self) -> bool:
        return utc_now() - self.proved_at <= READING


def weak_pin(pin: str) -> str | None:
    """Why this PIN is not allowed, or None."""
    if len(pin) != PIN_DIGITS or not (pin.isascii() and pin.isdigit()):
        return f"Use {PIN_DIGITS} digits."
    steps = {(int(b) - int(a)) % 10 for a, b in zip(pin, pin[1:], strict=False)}
    halves = pin[:2] * 3 == pin or pin[:3] * 2 == pin
    if steps in ({0}, {1}, {9}) or halves:
        return "That PIN is too easy to guess. Choose another."
    return None


class LockService:
    def __init__(self, *, locks: Repository[LockState], secret: str) -> None:
        self._locks = locks
        self._secret = secret
        self._pepper = hmac.new(
            secret.encode(), b"audaxity-pin-v1", hashlib.sha256
        ).digest()
        # Read on every request, so kept in memory. Every write goes through
        # `_save`, and there is one server process.
        self._states: dict[str, LockState] = {}
        self._guards: defaultdict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        self._challenges: dict[str, tuple[str, str, dt.datetime]] = {}

    # --- state ------------------------------------------------------------

    async def _state(self, user_id: str) -> LockState:
        state = self._states.get(user_id)
        if state is None:
            state = await self._locks.get(user_id) or LockState(
                id=user_id, user_id=user_id
            )
            self._states[user_id] = state
        return state

    async def _save(self, state: LockState) -> None:
        state.touch()
        self._states[state.user_id] = state
        await self._locks.put(state)

    async def enabled(self, user_id: str) -> bool:
        return (await self._state(user_id)).enabled

    def forget(self, user_id: str) -> None:
        """The account is gone; so is what we remember of its lock."""
        self._states.pop(user_id, None)

    async def status(
        self, user_id: str, *, unlock: Unlock | None, device_id: str | None = None
    ) -> LockStatus:
        state = await self._state(user_id)
        return LockStatus(
            enabled=state.enabled,
            unlocked=not state.enabled or unlock is not None,
            after_seconds=state.after_seconds,
            biometric=any(k.device_id == device_id for k in state.keys),
            pin_off=state.pin_off,
            wait_seconds=self._wait(state),
            failed_since=state.pin_failures + state.password_failures,
        )

    @staticmethod
    def _wait(state: LockState) -> int:
        if state.wait_until is None:
            return 0
        return max(0, int((state.wait_until - utc_now()).total_seconds()) + 1)

    # --- setting it up ----------------------------------------------------

    async def set_pin(
        self, user_id: str, pin: str, *, after_seconds: int | None = None
    ) -> Unlocked:
        """Turn the lock on, or change the PIN. Ends every other unlock."""
        if problem := weak_pin(pin):
            raise ValidationError(problem)
        async with self._guards[user_id]:
            state = await self._state(user_id)
            state.pin_hash = await asyncio.to_thread(
                hash_password, self._peppered(user_id, pin)
            )
            state.enabled = True
            state.pin_off = False
            state.pin_failures = state.password_failures = 0
            state.wait_until = None
            state.epoch += 1
            if after_seconds is not None:
                state.after_seconds = self._after(after_seconds)
            await self._save(state)
        log_event(logger, "lock.pin_set", user_id=user_id)
        return self._token(state)

    @staticmethod
    def _after(seconds: int) -> int:
        if seconds not in LOCK_AFTER_CHOICES:
            raise ValidationError(f"Choose one of {LOCK_AFTER_CHOICES} seconds.")
        return seconds

    async def set_after(self, user_id: str, seconds: int) -> None:
        async with self._guards[user_id]:
            state = await self._state(user_id)
            state.after_seconds = self._after(seconds)
            await self._save(state)

    async def turn_off(self, user_id: str) -> None:
        async with self._guards[user_id]:
            state = await self._state(user_id)
            state.enabled = False
            state.pin_hash = None
            state.keys = []
            state.pin_off = False
            state.pin_failures = state.password_failures = 0
            state.wait_until = None
            state.epoch += 1
            await self._save(state)
        log_event(logger, "lock.off", user_id=user_id)

    async def lock_everywhere(self, user_id: str) -> None:
        async with self._guards[user_id]:
            state = await self._state(user_id)
            state.epoch += 1
            await self._save(state)
        log_event(logger, "lock.everywhere", user_id=user_id)

    async def add_key(self, user_id: str, device_id: str, public_key: str) -> None:
        self._load_key(public_key)
        async with self._guards[user_id]:
            state = await self._state(user_id)
            if not state.enabled:
                raise ConflictError("Set a PIN first.")
            state.keys = [k for k in state.keys if k.device_id != device_id]
            state.keys.append(
                DeviceKey(device_id=device_id, public_key=public_key, added_at=utc_now())
            )
            state.keys = state.keys[-MAX_KEYS:]
            await self._save(state)
        log_event(logger, "lock.key_added", user_id=user_id)

    async def remove_key(self, user_id: str, device_id: str) -> None:
        async with self._guards[user_id]:
            state = await self._state(user_id)
            state.keys = [k for k in state.keys if k.device_id != device_id]
            await self._save(state)

    @staticmethod
    def _load_key(public_key: str) -> ec.EllipticCurvePublicKey:
        try:
            key = load_der_public_key(base64.b64decode(public_key, validate=True))
        except Exception as exc:
            raise ValidationError("That is not a usable key.") from exc
        if not isinstance(key, ec.EllipticCurvePublicKey) or key.curve.name != "secp256r1":
            raise ValidationError("That is not a usable key.")
        return key

    # --- opening it -------------------------------------------------------

    async def with_pin(self, user_id: str, pin: str) -> Unlocked:
        async with self._guards[user_id]:
            state = await self._openable(user_id)
            if state.pin_off or not state.pin_hash:
                raise LockedError("The PIN is switched off. Use your account password.")
            ok = await asyncio.to_thread(
                verify_password, self._peppered(user_id, pin), state.pin_hash
            )
            if not ok:
                state.pin_failures += 1
                if state.pin_failures >= PIN_LIMIT:
                    state.pin_off = True
                    self._note(state, "pin_off")
                    await self._save(state)
                    raise WrongError(
                        "Too many wrong PINs. Use your account password to get back in."
                    )
                await self._failed(state, "wrong_pin", PIN_WAITS.get(state.pin_failures, 0))
                raise WrongError(self._wrong("PIN", state))
            return await self._opened(state)

    async def with_password(self, user: User, password: str) -> Unlocked:
        async with self._guards[user.id]:
            state = await self._openable(user.id)
            if not await asyncio.to_thread(verify_password, password, user.password_hash):
                state.password_failures += 1
                over = state.password_failures - 5
                wait = 0 if over < 0 else min(3600, 30 * 2**over)
                await self._failed(state, "wrong_password", wait)
                raise WrongError(self._wrong("password", state))
            return await self._opened(state)

    def challenge(self, user_id: str, device_id: str) -> str:
        """A question only this phone can sign, once, within two minutes."""
        now = utc_now()
        self._challenges = {
            k: v for k, v in self._challenges.items() if now - v[2] < CHALLENGE_LASTS
        }
        value = base64.b64encode(secrets.token_bytes(32)).decode()
        self._challenges[value] = (user_id, device_id, now)
        return value

    async def with_key(
        self, user_id: str, device_id: str, challenge: str, signature: str
    ) -> Unlocked:
        async with self._guards[user_id]:
            state = await self._openable(user_id, guessable=False)
            asked = self._challenges.pop(challenge, None)
            key = next((k for k in state.keys if k.device_id == device_id), None)
            if (
                asked is None
                or key is None
                or asked[:2] != (user_id, device_id)
                or utc_now() - asked[2] >= CHALLENGE_LASTS
            ):
                raise WrongError("That fingerprint check has expired. Try again.")
            try:
                self._load_key(key.public_key).verify(
                    base64.b64decode(signature),
                    challenge.encode(),
                    ec.ECDSA(hashes.SHA256()),
                )
            except (InvalidSignature, ValueError) as exc:
                self._note(state, "wrong_fingerprint")
                await self._save(state)
                raise WrongError("That did not match. Use your PIN.") from exc
            return await self._opened(state)

    async def _openable(self, user_id: str, *, guessable: bool = True) -> LockState:
        state = await self._state(user_id)
        if not state.enabled:
            raise ConflictError("The lock is not on.")
        # A signature cannot be guessed, so somebody trying PINs on the phone
        # does not keep its owner's finger out.
        if not guessable:
            return state
        if wait := self._wait(state):
            raise WaitError(f"Too many tries. Wait {_spoken(wait)} and try again.")
        return state

    @staticmethod
    def _wrong(what: str, state: LockState) -> str:
        wait = LockService._wait(state)
        if wait:
            return f"Wrong {what}. Wait {_spoken(wait)} before trying again."
        left = PIN_LIMIT - state.pin_failures
        if what == "PIN" and left <= 3:
            return f"Wrong PIN. {left} tries left."
        return f"Wrong {what}."

    async def _failed(self, state: LockState, what: str, wait: int) -> None:
        if wait:
            state.wait_until = utc_now() + dt.timedelta(seconds=wait)
        self._note(state, what)
        await self._save(state)

    @staticmethod
    def _note(state: LockState, what: str) -> None:
        state.events = [*state.events, LockEvent(at=utc_now(), what=what)][-MAX_EVENTS:]
        log_event(logger, "lock.refused", user_id=state.user_id, what=what)

    async def _opened(self, state: LockState) -> Unlocked:
        failed = state.pin_failures + state.password_failures
        if failed:
            state.password_failures = 0
            state.wait_until = None
            # A switched-off PIN stays off until a new one is chosen.
            state.pin_failures = PIN_LIMIT if state.pin_off else 0
            await self._save(state)
        opened = self._token(state)
        opened.failed_since = failed
        return opened

    def _peppered(self, user_id: str, pin: str) -> str:
        return hmac.new(
            self._pepper, f"{user_id}:{pin}".encode(), hashlib.sha256
        ).hexdigest()

    # --- the token --------------------------------------------------------

    def _token(self, state: LockState, proved_at: dt.datetime | None = None) -> Unlocked:
        now = utc_now()
        proved = proved_at or now
        expires = min(now + dt.timedelta(minutes=TOKEN_MINUTES), proved + LONGEST)
        token = jwt.encode(
            {
                "sub": state.user_id,
                "purpose": PURPOSE,
                "epoch": state.epoch,
                "proved": proved.timestamp(),
                "exp": int(expires.timestamp()),
            },
            self._secret,
            algorithm="HS256",
        )
        return Unlocked(
            token=token,
            expires_in=int((expires - now).total_seconds()),
            pin_off=state.pin_off,
        )

    async def check(self, user_id: str, token: str | None) -> Unlock | None:
        """The unlock this token stands for, or None. Never raises."""
        if not token:
            return None
        try:
            claims = jwt.decode(token, self._secret, algorithms=["HS256"])
            proved = dt.datetime.fromtimestamp(float(claims["proved"]), dt.UTC)
        except (jwt.InvalidTokenError, KeyError, TypeError, ValueError):
            return None
        state = await self._state(user_id)
        if (
            claims.get("purpose") != PURPOSE
            or claims.get("sub") != user_id
            or claims.get("epoch") != state.epoch
            or utc_now() - proved > LONGEST
        ):
            return None
        return Unlock(proved_at=proved)

    async def renew(self, user_id: str, unlock: Unlock) -> Unlocked:
        """Thirty more minutes, still counted from the same proof."""
        return self._token(await self._state(user_id), unlock.proved_at)


def _spoken(seconds: int) -> str:
    if seconds < 90:
        return f"{seconds} seconds"
    return f"{-(-seconds // 60)} minutes"
