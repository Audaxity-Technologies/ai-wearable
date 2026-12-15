"""Encryption at rest, and an honest account of what it protects.

## What this defends against, and what it does not

It defends against the data LEAVING the machine without the key: a stolen
laptop whose disk is imaged, a backup drive, a directory synced to cloud
storage by accident, a server snapshot. In every one of those the audio
and transcripts are now unreadable.

It does NOT defend against someone who has the running machine. The key
lives in `.env` beside the data, so anyone who can read the data directory
can almost certainly read the key too. Pretending otherwise would be the
dangerous kind of security theatre - the kind that makes people relax.

Doing better means a key the machine does not hold: a passphrase typed at
start-up, or an OS keychain. Both are real options later and both cost
something this product does not yet have (a start-up prompt, a desktop
integration). This is the version that is strictly better than plaintext
and claims nothing more.

## The envelope, and why it carries a magic number

    AUDX1\\0 | nonce (12 bytes) | ciphertext + GCM tag

The magic prefix is what makes adoption survivable. Existing data is
plaintext, and rewriting 33 MB of audio and every JSON file in one step -
with no way back if it half-finished - is how you lose someone's archive.
Instead `open` passes anything without the prefix straight through, so
plaintext stays readable, anything rewritten becomes encrypted, and the
migration script can walk the rest at its own pace. A file half-migrated
is still entirely readable.

AES-256-GCM is authenticated: a tampered file fails to decrypt rather than
returning plausible nonsense. The nonce is random per write, 12 bytes, as
the mode requires, and is never reused because it is never derived from
anything.

## Never log the key, or what it protects

Nothing in this module prints plaintext, ciphertext or key material, and
`describe()` exists so the health endpoint can report that encryption is
on without reporting anything about the key.
"""

from __future__ import annotations

import base64
import os
import threading
from typing import Protocol

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from app.core.errors import AudaxityError

#: Marks a payload this module wrote. Anything without it is treated as
#: legacy plaintext and returned unchanged - see the module docs.
MAGIC = b"AUDX1\0"
NONCE_BYTES = 12
KEY_BYTES = 32


class DecryptionError(AudaxityError):
    """The key is wrong, or the file has been altered.

    Deliberately NOT a "corrupt file" error. AES-GCM cannot tell those two
    apart, and guessing would mean telling the user their data is damaged
    when in fact the key changed - which sends them deleting things.
    """


#: HKDF parameters, from Omi's `utils/encryption.py`. The info string is
#: domain separation: a key derived for user data must never coincide with one
#: derived for anything else from the same master secret.
HKDF_INFO = b"user-data-encryption"

#: Derived keys are cached because HKDF is called per blob read, not per
#: process. Bounded so a long-lived server cannot grow a key per user id it has
#: ever seen - including ones an attacker supplies.
_DERIVED_CACHE_MAX = 10_000
_derived_cache: dict[tuple[bytes, str], bytes] = {}
_derive_lock = threading.Lock()


def derive_user_key(master: bytes, user_id: str) -> bytes:
    """A per-user key from the master secret.

    HKDF-SHA256 with the user id as salt, which is Omi's construction. The
    master secret still unlocks everything - anyone holding it can derive any
    user's key - so this is not isolation from the operator, and claiming
    otherwise would be the security theatre `core/crypto`'s own docstring
    warns about.

    What it does buy, and the reason it is worth having:

    - **A tenancy bug fails loudly.** Audio written for one user cannot be
      read in another user's context; it raises instead of returning bytes.
      That turns the worst class of bug in a product like this - one person's
      conversation served to another - from silent into impossible.
    - **It is the prerequisite for storing audio anywhere but this disk.** A
      per-user key is what lets one user's audio be handed to a backup or a
      bucket without handing over everyone's.
    """
    if not user_id:
        raise ValueError("Cannot derive a key without a user id.")

    cache_key = (master, user_id)
    with _derive_lock:
        hit = _derived_cache.get(cache_key)
        if hit is not None:
            return hit

    derived = HKDF(
        algorithm=hashes.SHA256(),
        length=KEY_BYTES,
        salt=user_id.encode("utf-8"),
        info=HKDF_INFO,
    ).derive(master)

    with _derive_lock:
        if len(_derived_cache) >= _DERIVED_CACHE_MAX:
            # Bounded, and simply cleared rather than evicted by age: the only
            # cost of a miss is one HKDF, which is microseconds.
            _derived_cache.clear()
        _derived_cache[cache_key] = derived
    return derived


class Cipher(Protocol):
    """Seals bytes for storage and opens them again."""

    @property
    def enabled(self) -> bool: ...

    def describe(self) -> str: ...

    def seal(self, plaintext: bytes) -> bytes: ...

    def open(self, stored: bytes) -> bytes: ...

    def for_user(self, user_id: str) -> "Cipher": ...


class NullCipher:
    """Stores plaintext. The default, and honest about it."""

    @property
    def enabled(self) -> bool:
        return False

    def describe(self) -> str:
        return "off: data is stored unencrypted"

    def for_user(self, user_id: str) -> "NullCipher":
        # Encryption is off; there is nothing to derive.
        return self

    def seal(self, plaintext: bytes) -> bytes:
        return plaintext

    def open(self, stored: bytes) -> bytes:
        """Reads encrypted data as a clear failure, not as garbage.

        Turning encryption OFF after turning it on is the easy mistake,
        and the sympathetic failure - returning the ciphertext as if it
        were content - would surface as unreadable transcripts and a
        pipeline that "lost" everything.
        """
        if stored.startswith(MAGIC):
            raise DecryptionError(
                "This data is encrypted and no encryption key is configured. "
                "Restore ENCRYPTION_KEY in .env."
            )
        return stored


class AesGcmCipher:
    """AES-256-GCM, one random nonce per write."""

    def __init__(self, key: bytes) -> None:
        if len(key) != KEY_BYTES:
            raise ValueError(
                f"Encryption key must be {KEY_BYTES} bytes, got {len(key)}"
            )
        self._key = key
        self._aead = AESGCM(key)

    def for_user(self, user_id: str) -> "AesGcmCipher":
        """A cipher that can only read this user's data.

        Data sealed by one user's cipher raises `DecryptionError` in
        another's: GCM authenticates, so a wrong key fails rather than
        returning plausible nonsense.
        """
        return AesGcmCipher(derive_user_key(self._key, user_id))

    @property
    def enabled(self) -> bool:
        return True

    def describe(self) -> str:
        # Says that it is on and nothing whatsoever about the key.
        return "aes-256-gcm"

    def seal(self, plaintext: bytes) -> bytes:
        nonce = os.urandom(NONCE_BYTES)
        return MAGIC + nonce + self._aead.encrypt(nonce, plaintext, None)

    def open(self, stored: bytes) -> bytes:
        if not stored.startswith(MAGIC):
            # Legacy plaintext, written before encryption was turned on.
            # Passing it through is what makes migration survivable.
            return stored
        body = stored[len(MAGIC) :]
        if len(body) < NONCE_BYTES:
            raise DecryptionError("Encrypted payload is truncated.")
        nonce, payload = body[:NONCE_BYTES], body[NONCE_BYTES:]
        try:
            return self._aead.decrypt(nonce, payload, None)
        except InvalidTag as exc:
            raise DecryptionError(
                "Could not decrypt. The key does not match this data, or the "
                "file has been altered."
            ) from exc


def generate_key() -> str:
    """A new base64 key, for writing into `.env`.

    Returned rather than printed. The caller decides where it goes, and
    nothing in this module ever logs it.
    """
    return base64.b64encode(AESGCM.generate_key(bit_length=256)).decode()


def build_cipher(
    encoded_key: str | None, *, required: bool = False
) -> Cipher:
    """The cipher the app runs with. Empty key means plaintext.

    A key that is set but malformed is an error rather than a silent
    fallback: falling back to plaintext when someone has clearly asked for
    encryption would write unencrypted data while the operator believed it
    was protected, which is worse than not starting.

    `required` makes a *missing* key fatal too. It is off by default because
    this product runs on a laptop where plaintext is a deliberate, documented
    choice - but any deployment whose threat model assumes encryption should
    set it, because the failure it prevents is silent and permanent: writing
    a month of transcripts in the clear while believing otherwise. Omi
    refuses to start outright; we let the operator choose, and refuse to let
    them choose it by accident.
    """
    raw = (encoded_key or "").strip()
    if not raw:
        if required:
            raise ValueError(
                "REQUIRE_ENCRYPTION is set but "
                "ENCRYPTION_KEY is empty. Generate one with "
                "`python -m scripts.new_encryption_key`, or unset the "
                "requirement to store data in the clear."
            )
        return NullCipher()
    try:
        key = base64.b64decode(raw, validate=True)
    except Exception as exc:
        raise ValueError(
            "ENCRYPTION_KEY is not valid base64. Generate one with "
            "`python -m scripts.new_encryption_key`."
        ) from exc
    return AesGcmCipher(key)
