"""Encryption at rest.

Three properties carry this feature, and the third is the one that
decides whether it can be turned on at all:

- what goes to disk is not readable
- altered data fails loudly rather than decoding to nonsense
- plaintext written BEFORE encryption was enabled still reads

Without the third, turning encryption on means rewriting every file in
one step with no way back if it half-finishes. With it, a half-migrated
store is entirely readable.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from app.core.crypto import (
    MAGIC,
    AesGcmCipher,
    DecryptionError,
    NullCipher,
    build_cipher,
    generate_key,
)
from app.models.domain import Session
from app.repositories.blob import LocalBlobStore
from app.repositories.json_repo import JsonRepository

pytestmark = pytest.mark.anyio

SECRET = b"I will send the contract on Monday."


@pytest.fixture
def cipher() -> AesGcmCipher:
    return build_cipher(generate_key())  # type: ignore[return-value]


# --- the cipher -----------------------------------------------------------


def test_sealed_bytes_do_not_contain_the_plaintext(cipher) -> None:
    sealed = cipher.seal(SECRET)
    assert SECRET not in sealed
    assert sealed.startswith(MAGIC)
    assert cipher.open(sealed) == SECRET


def test_every_write_uses_a_fresh_nonce(cipher) -> None:
    """Identical input must not produce identical output.

    A reused nonce in GCM is catastrophic, not untidy: two messages under
    the same key and nonce leak their XOR and the authentication key.
    """
    assert cipher.seal(SECRET) != cipher.seal(SECRET)


def test_altered_data_fails_rather_than_decoding_to_nonsense(cipher) -> None:
    sealed = bytearray(cipher.seal(SECRET))
    sealed[-1] ^= 0x01

    with pytest.raises(DecryptionError):
        cipher.open(bytes(sealed))


def test_the_wrong_key_fails_loudly(cipher) -> None:
    other = build_cipher(generate_key())
    with pytest.raises(DecryptionError):
        other.open(cipher.seal(SECRET))


def test_plaintext_written_before_encryption_still_reads(cipher) -> None:
    """The property that makes adoption survivable.

    Anything without the magic prefix is legacy plaintext and is returned
    unchanged, so a store that is half-migrated is entirely readable.
    """
    assert cipher.open(SECRET) == SECRET


def test_turning_encryption_off_is_a_clear_failure() -> None:
    """The sympathetic failure here would be the dangerous one.

    Returning ciphertext as if it were content would surface as
    unreadable transcripts and a pipeline that appears to have lost
    everything, days after the key went missing.
    """
    sealed = build_cipher(generate_key()).seal(SECRET)
    with pytest.raises(DecryptionError):
        NullCipher().open(sealed)


def test_no_key_means_plaintext_and_says_so() -> None:
    plain = build_cipher("")
    assert not plain.enabled
    assert "unencrypted" in plain.describe()
    assert plain.seal(SECRET) == SECRET


def test_a_malformed_key_stops_the_app() -> None:
    # Falling back to plaintext would write unencrypted data while the
    # operator believed it was protected.
    with pytest.raises(ValueError):
        build_cipher("not base64 at all !!")


def test_describe_never_leaks_the_key() -> None:
    key = generate_key()
    described = build_cipher(key).describe()
    assert key not in described
    assert described == "aes-256-gcm"


# --- through the stores ---------------------------------------------------


async def test_the_json_store_writes_ciphertext(tmp_path: Path, cipher) -> None:
    path = tmp_path / "sessions.json"
    repo: JsonRepository[Session] = JsonRepository(path, Session, cipher=cipher)
    await repo.put(
        Session(
            id="s1",
            user_id="manan",
            tz="Asia/Kolkata",
            started_at=__import__("datetime").datetime.now(
                __import__("datetime").UTC
            ),
            transcript="the contract is signed",
        )
    )

    on_disk = path.read_bytes()
    assert b"the contract is signed" not in on_disk
    assert b"manan" not in on_disk
    assert on_disk.startswith(MAGIC)


async def test_the_json_store_reads_its_own_writes(tmp_path: Path, cipher) -> None:
    import datetime as dt

    path = tmp_path / "sessions.json"
    written: JsonRepository[Session] = JsonRepository(path, Session, cipher=cipher)
    await written.put(
        Session(
            id="s1",
            user_id="manan",
            tz="Asia/Kolkata",
            started_at=dt.datetime(2026, 11, 29, tzinfo=dt.UTC),
            transcript="the contract is signed",
        )
    )

    # A second repository over the same file: no shared cache.
    reopened: JsonRepository[Session] = JsonRepository(
        path, Session, cipher=cipher
    )
    found = await reopened.get("s1")
    assert found is not None
    assert found.transcript == "the contract is signed"


async def test_a_plaintext_store_is_read_after_encryption_is_enabled(
    tmp_path: Path, cipher
) -> None:
    """The migration path, end to end.

    A store written before the key existed must keep working, and the
    next write turns it into ciphertext.
    """
    import datetime as dt

    path = tmp_path / "sessions.json"
    plain: JsonRepository[Session] = JsonRepository(path, Session)
    await plain.put(
        Session(
            id="s1",
            user_id="manan",
            tz="Asia/Kolkata",
            started_at=dt.datetime(2026, 11, 29, tzinfo=dt.UTC),
        )
    )
    assert not path.read_bytes().startswith(MAGIC)

    encrypted: JsonRepository[Session] = JsonRepository(
        path, Session, cipher=cipher
    )
    assert await encrypted.get("s1") is not None

    await encrypted.put(
        Session(
            id="s2",
            user_id="manan",
            tz="Asia/Kolkata",
            started_at=dt.datetime(2026, 11, 29, tzinfo=dt.UTC),
        )
    )
    assert path.read_bytes().startswith(MAGIC)
    # ...and the original row survived the rewrite.
    assert await encrypted.get("s1") is not None


async def test_audio_is_unreadable_on_disk(tmp_path: Path, cipher) -> None:
    store = LocalBlobStore(tmp_path / "audio", cipher=cipher)
    audio = b"RIFF" + b"\x00" * 2048 + b"spoken words"

    await store.put("s1/seg.wav", audio)

    raw = (tmp_path / "audio" / "s1" / "seg.wav").read_bytes()
    assert b"spoken words" not in raw
    assert raw.startswith(MAGIC)
    assert await store.get("s1/seg.wav") == audio


async def test_legacy_audio_still_plays(tmp_path: Path, cipher) -> None:
    plain = LocalBlobStore(tmp_path / "audio")
    await plain.put("s1/old.wav", b"recorded before the key existed")

    encrypted = LocalBlobStore(tmp_path / "audio", cipher=cipher)
    assert await encrypted.get("s1/old.wav") == b"recorded before the key existed"


async def test_storage_size_measures_what_is_on_disk(
    tmp_path: Path, cipher
) -> None:
    # The report is about disk usage, so the envelope counts. A figure
    # that reported plaintext length would understate every file.
    store = LocalBlobStore(tmp_path / "audio", cipher=cipher)
    await store.put("s1/seg.wav", b"a" * 1000)

    assert await store.size("s1/seg.wav") > 1000
