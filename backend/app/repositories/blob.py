"""Blob storage for audio.

`LocalBlobStore` writes under DATA_DIR/audio/<session_id>/<segment_id>.<ext>.
An R2/S3 implementation satisfying the same Protocol replaces it at deploy
time without touching callers.
"""

from __future__ import annotations

import asyncio
import re
from pathlib import Path

from app.core.crypto import Cipher, NullCipher
from app.core.errors import NotFoundError

#: Accepted upload types, mapped to the extension used on disk. Groq accepts
#: all of these; the extension matters because it is sent as the filename.
MIME_EXTENSIONS: dict[str, str] = {
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/wave": "wav",
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/mp4": "m4a",
    "audio/m4a": "m4a",
    "audio/x-m4a": "m4a",
    "audio/aac": "aac",
    "audio/ogg": "ogg",
    "audio/opus": "ogg",
    "audio/webm": "webm",
    "audio/flac": "flac",
}


def extension_for(mime_type: str) -> str | None:
    return MIME_EXTENSIONS.get(mime_type.split(";")[0].strip().lower())


#: A user id that is safe to use as a directory name. Deliberately strict:
#: the path guard in `_path` would catch an escape anyway, but a key is also
#: the thing a per-user encryption key is derived from, so an id that can be
#: spelled two ways is an id whose audio can be sealed two ways.
_SAFE_USER = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._@-]*$")


def blob_key(
    user_id: str, session_id: str, segment_id: str, extension: str
) -> str:
    """Where a segment's audio lives, with the owner first.

    The user id leads the key so the store can derive that user's encryption
    key without the caller passing it to every read - and so one user's audio
    is one subtree, which is what makes it possible to hand a single user's
    recordings to a backup or a bucket later.

    Keys already stored on existing segments have the older two-part shape
    and keep working: `Segment.blob_key` is persisted, never recomputed, so
    nothing needs rewriting. See `LocalBlobStore._cipher_for`.
    """
    if not _SAFE_USER.fullmatch(user_id):
        raise ValueError(f"Unsafe user id for a blob key: {user_id!r}")
    return f"{user_id}/{session_id}/{segment_id}.{extension}"


class LocalBlobStore:
    def __init__(self, root: Path, *, cipher: Cipher | None = None) -> None:
        self._root = root
        self._root.mkdir(parents=True, exist_ok=True)
        self._cipher = cipher or NullCipher()

    def _cipher_for(self, key: str) -> Cipher:
        """The cipher this blob is sealed with.

        Three-part keys are user-scoped and get a derived key. Two-part keys
        were written before that and are sealed with the master key; reading
        them with a derived one would fail, so the shape of the key decides.
        This is the same migration posture as the `AUDX1` prefix itself:
        old data stays readable, new data is better protected, and nothing
        has to be rewritten in one risky pass.
        """
        parts = key.split("/")
        if len(parts) < 3:
            return self._cipher
        return self._cipher.for_user(parts[0])

    def _path(self, key: str) -> Path:
        path = (self._root / key).resolve()
        root = self._root.resolve()
        # Guard against a crafted key escaping the audio directory.
        if not path.is_relative_to(root):
            raise ValueError(f"Blob key escapes storage root: {key!r}")
        return path

    async def put(self, key: str, data: bytes) -> str:
        path = self._path(key)
        cipher = self._cipher_for(key)

        def _write() -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(path.suffix + ".tmp")
            tmp.write_bytes(cipher.seal(data))
            tmp.replace(path)

        await asyncio.to_thread(_write)
        return key

    async def get(self, key: str) -> bytes:
        path = self._path(key)
        if not path.exists():
            raise NotFoundError(f"Audio blob not found: {key}")
        stored = await asyncio.to_thread(path.read_bytes)
        return self._cipher_for(key).open(stored)

    async def delete(self, key: str) -> bool:
        path = self._path(key)
        if not path.exists():
            return False
        await asyncio.to_thread(path.unlink)
        return True

    async def exists(self, key: str) -> bool:
        return self._path(key).exists()

    async def size(self, key: str) -> int:
        """Bytes on disk, or 0 when the blob is already gone.

        Zero rather than raising: the caller is adding up what storage
        holds, and one missing file is not a failure of the total. It also
        makes the sum self-correcting if a blob is removed by hand.
        """
        path = self._path(key)

        def _measure() -> int:
            try:
                return path.stat().st_size
            except OSError:
                return 0

        return await asyncio.to_thread(_measure)


BLOB_SCHEMA = """
CREATE TABLE IF NOT EXISTS blobs (
    key   text  PRIMARY KEY,
    data  bytea NOT NULL,
    size  integer NOT NULL
);
"""


class PostgresBlobStore(LocalBlobStore):
    """Audio kept in the database, for a host that wipes its disk.

    Free hosts restart often and lose their files each time; a recording
    uploaded just before one would be gone before it was transcribed. Sealed
    with the same cipher, per user, as on disk. `size` is the stored size,
    as the file store reports it.
    """

    def __init__(self, store, *, cipher: Cipher | None = None) -> None:  # noqa: ANN001
        self._store = store
        self._cipher = cipher or NullCipher()
        self._ready = False

    async def _run(self, work):  # noqa: ANN001, ANN202
        if not self._ready:
            await self._store.run(lambda conn: conn.execute(BLOB_SCHEMA))
            self._ready = True
        return await self._store.run(work)

    async def put(self, key: str, data: bytes) -> str:
        sealed = self._cipher_for(key).seal(data)
        await self._run(
            lambda conn: conn.execute(
                "INSERT INTO blobs (key, data, size) VALUES (%s, %s, %s) "
                "ON CONFLICT (key) DO UPDATE SET data = EXCLUDED.data, size = EXCLUDED.size",
                (key, sealed, len(sealed)),
            )
        )
        return key

    async def get(self, key: str) -> bytes:
        row = await self._run(
            lambda conn: conn.execute("SELECT data FROM blobs WHERE key = %s", (key,)).fetchone()
        )
        if row is None:
            raise NotFoundError(f"Audio blob not found: {key}")
        return self._cipher_for(key).open(bytes(row[0]))

    async def delete(self, key: str) -> bool:
        cursor = await self._run(
            lambda conn: conn.execute("DELETE FROM blobs WHERE key = %s", (key,))
        )
        return cursor.rowcount > 0

    async def exists(self, key: str) -> bool:
        return await self.size(key) > 0

    async def size(self, key: str) -> int:
        row = await self._run(
            lambda conn: conn.execute("SELECT size FROM blobs WHERE key = %s", (key,)).fetchone()
        )
        return int(row[0]) if row else 0
