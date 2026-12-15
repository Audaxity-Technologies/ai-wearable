"""Per-user key derivation. See docs/OMI_ADOPTION_PLAN.md §E1."""

from __future__ import annotations

import base64
import os

import pytest

from app.core.crypto import (
    HKDF_INFO,
    KEY_BYTES,
    AesGcmCipher,
    DecryptionError,
    NullCipher,
    build_cipher,
    derive_user_key,
)
from app.repositories.blob import LocalBlobStore, blob_key


@pytest.fixture
def master() -> bytes:
    return os.urandom(KEY_BYTES)


@pytest.fixture
def cipher(master: bytes) -> AesGcmCipher:
    return AesGcmCipher(master)


# --- the derivation ----------------------------------------------------------


def test_a_derived_key_is_the_right_length(master: bytes) -> None:
    assert len(derive_user_key(master, "manan")) == KEY_BYTES


def test_derivation_is_deterministic(master: bytes) -> None:
    """The same user must get the same key, or yesterday's audio is lost."""
    assert derive_user_key(master, "manan") == derive_user_key(master, "manan")


def test_two_users_get_different_keys(master: bytes) -> None:
    assert derive_user_key(master, "manan") != derive_user_key(master, "pulkit")


def test_a_derived_key_is_not_the_master(master: bytes) -> None:
    assert derive_user_key(master, "manan") != master


def test_a_different_master_gives_a_different_key() -> None:
    first, second = os.urandom(KEY_BYTES), os.urandom(KEY_BYTES)
    assert derive_user_key(first, "manan") != derive_user_key(second, "manan")


def test_deriving_without_a_user_is_refused(master: bytes) -> None:
    """An empty id would silently give every anonymous write one shared key."""
    with pytest.raises(ValueError):
        derive_user_key(master, "")


def test_the_info_string_separates_domains() -> None:
    """Domain separation: a key derived for user data must not coincide with
    one derived for anything else from the same secret."""
    assert HKDF_INFO == b"user-data-encryption"


# --- what it actually buys ----------------------------------------------------


def test_one_users_data_cannot_be_read_as_anothers(cipher: AesGcmCipher) -> None:
    """The point of the whole exercise.

    The worst bug a product like this can have is serving one person's
    conversation to another. With a derived key that bug raises instead of
    returning bytes.
    """
    sealed = cipher.for_user("manan").seal(b"the investor call")
    assert cipher.for_user("manan").open(sealed) == b"the investor call"
    with pytest.raises(DecryptionError):
        cipher.for_user("pulkit").open(sealed)


def test_the_master_cipher_cannot_read_a_derived_blob(
    cipher: AesGcmCipher,
) -> None:
    sealed = cipher.for_user("manan").seal(b"the investor call")
    with pytest.raises(DecryptionError):
        cipher.open(sealed)


def test_tampering_is_still_caught(cipher: AesGcmCipher) -> None:
    sealed = bytearray(cipher.for_user("manan").seal(b"the investor call"))
    sealed[-1] ^= 0x01
    with pytest.raises(DecryptionError):
        cipher.for_user("manan").open(bytes(sealed))


def test_with_encryption_off_there_is_nothing_to_derive() -> None:
    off = NullCipher()
    assert off.for_user("manan") is off
    assert off.for_user("manan").enabled is False


# --- the start-up refusal -----------------------------------------------------


def test_a_missing_key_is_plaintext_by_default() -> None:
    """A laptop storing plaintext is a documented choice."""
    assert build_cipher("").enabled is False


def test_a_missing_key_is_fatal_when_encryption_is_required() -> None:
    """The failure this prevents is silent and permanent: a month of
    transcripts written in the clear while the operator believed otherwise."""
    with pytest.raises(ValueError, match="REQUIRE_ENCRYPTION"):
        build_cipher("", required=True)


def test_a_malformed_key_is_fatal_either_way() -> None:
    for required in (False, True):
        with pytest.raises(ValueError):
            build_cipher("not base64!!", required=required)


def test_a_short_key_is_refused() -> None:
    with pytest.raises(ValueError, match="32 bytes"):
        build_cipher(base64.b64encode(os.urandom(16)).decode())


# --- audio at rest -------------------------------------------------------------


def test_a_blob_key_leads_with_its_owner() -> None:
    assert blob_key("manan", "sess", "seg", "wav") == "manan/sess/seg.wav"


@pytest.mark.parametrize("bad", ["../etc", "a/b", "", ".hidden", "who?"])
def test_an_unsafe_user_id_cannot_become_a_path(bad: str) -> None:
    """A key is also what the encryption key is derived from, so an id that
    can be spelled two ways is audio that can be sealed two ways."""
    with pytest.raises(ValueError):
        blob_key(bad, "sess", "seg", "wav")


async def test_audio_is_sealed_with_its_owners_key(
    tmp_path, cipher: AesGcmCipher
) -> None:
    store = LocalBlobStore(tmp_path, cipher=cipher)
    key = blob_key("manan", "sess", "seg", "wav")
    await store.put(key, b"forty five seconds of audio")

    assert await store.get(key) == b"forty five seconds of audio"
    # On disk it is neither plaintext nor master-readable.
    raw = (tmp_path / key).read_bytes()
    assert b"forty five seconds" not in raw
    with pytest.raises(DecryptionError):
        cipher.open(raw)


async def test_audio_written_before_this_still_opens(
    tmp_path, cipher: AesGcmCipher
) -> None:
    """`Segment.blob_key` is persisted, never recomputed, so old two-part keys
    keep arriving. They were sealed with the master key and must still read:
    nothing gets rewritten in one risky pass."""
    store = LocalBlobStore(tmp_path, cipher=cipher)
    legacy = "sess/seg.wav"
    await store.put(legacy, b"older audio")
    assert await store.get(legacy) == b"older audio"


async def test_a_users_audio_is_one_subtree(tmp_path, cipher: AesGcmCipher) -> None:
    """What makes it possible to hand one user's recordings to a backup
    without handing over everyone's."""
    store = LocalBlobStore(tmp_path, cipher=cipher)
    await store.put(blob_key("manan", "s1", "a", "wav"), b"a")
    await store.put(blob_key("pulkit", "s2", "b", "wav"), b"b")

    assert sorted(p.name for p in tmp_path.iterdir()) == ["manan", "pulkit"]
