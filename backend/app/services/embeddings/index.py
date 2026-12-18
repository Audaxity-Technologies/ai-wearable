"""Per-user vectors, kept in step with the text they were computed from.

## One file per user, sealed like everything else

Vectors live in one blob per user and model, `{user}/vectors/{model}.bin`,
through the same `BlobStore` and cipher as audio. The user-scoped key shape
gets the per-user derived key, so one user's vectors cannot be read with
another's. Embeddings leak meaning (a vector can be inverted back to a rough
paraphrase of its text), so they are protected like the transcript itself.

Sizing, from the design doc: a heavy user speaks ~550k spans a year; at 384
float32 dimensions that is ~0.8 GB, and brute-force cosine over it is
milliseconds. No approximate index is needed for one person. The file is
rewritten whole on change, which is fine at today's sizes and is the first
thing pgvector (P7) replaces.

## Synced, not maintained

`sync` is given every text the caller can currently retrieve, keyed by a
stable id, and makes the stored vectors match exactly:

- a key it has never seen is embedded - which is how existing history gets
  backfilled, with no migration;
- a key whose text changed (a corrected transcript, an edited memory) is
  re-embedded, detected by a hash of the text;
- a key no longer present is dropped - so a deleted conversation's vectors do
  not outlive it past the next query, and `forget` removes them at once.

That makes the index impossible to get out of step for longer than one query,
and losing the file loses nothing: the next query rebuilds it.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field

import numpy as np

from app.core.logging import get_logger, log_event
from app.repositories.base import BlobStore
from app.services.embeddings.base import Embedder

logger = get_logger(__name__)


def vector_key(kind: str, *parts: str) -> str:
    """Stable index key: `u` sentence, `s` conversation summary, `m` memory,
    `t` task. Conversation-derived keys start `u:{session}:` or `s:{session}`
    so deleting a conversation can drop them by prefix."""
    return f"{kind}:" + ":".join(parts)


def _digest(text: str) -> str:
    return hashlib.blake2b(text.encode("utf-8"), digest_size=8).hexdigest()


def _slug(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", name).strip("-").lower()


@dataclass
class Vectors:
    """One user's vectors: row `i` of `matrix` belongs to `keys[i]`."""

    keys: list[str] = field(default_factory=list)
    hashes: list[str] = field(default_factory=list)
    matrix: np.ndarray = field(
        default_factory=lambda: np.zeros((0, 0), dtype=np.float32)
    )

    def __len__(self) -> int:
        return len(self.keys)

    def similarities(self, query: np.ndarray) -> dict[str, float]:
        """Cosine similarity of every stored text to `query`.

        Both sides are unit length, so this is a dot product.
        """
        if not self.keys:
            return {}
        scores = self.matrix @ query.astype(np.float32)
        return dict(zip(self.keys, (float(s) for s in scores), strict=True))

    def to_bytes(self, model: str) -> bytes:
        header = json.dumps(
            {
                "model": model,
                "dimensions": int(self.matrix.shape[1]) if self.keys else 0,
                "keys": self.keys,
                "hashes": self.hashes,
            },
            separators=(",", ":"),
        ).encode("utf-8")
        return header + b"\n" + self.matrix.astype(np.float32).tobytes()

    @classmethod
    def from_bytes(cls, data: bytes, model: str) -> Vectors:
        header_raw, _, body = data.partition(b"\n")
        header = json.loads(header_raw)
        if header.get("model") != model or not header.get("keys"):
            # Another model's vectors are not comparable: start again.
            return cls()
        matrix = np.frombuffer(body, dtype=np.float32).reshape(
            len(header["keys"]), header["dimensions"]
        )
        return cls(list(header["keys"]), list(header["hashes"]), matrix.copy())


class VectorIndex:
    def __init__(self, *, embedder: Embedder, store: BlobStore) -> None:
        self.embedder = embedder
        self._store = store
        self._cache: dict[str, Vectors] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    def _key(self, user_id: str) -> str:
        return f"{user_id}/vectors/{_slug(self.embedder.name)}.bin"

    def _lock(self, user_id: str) -> asyncio.Lock:
        return self._locks.setdefault(user_id, asyncio.Lock())

    async def _load(self, user_id: str) -> Vectors:
        if user_id in self._cache:
            return self._cache[user_id]
        key = self._key(user_id)
        vectors = Vectors()
        if await self._store.exists(key):
            vectors = Vectors.from_bytes(
                await self._store.get(key), self.embedder.name
            )
        self._cache[user_id] = vectors
        return vectors

    async def _save(self, user_id: str, vectors: Vectors) -> None:
        self._cache[user_id] = vectors
        key = self._key(user_id)
        if vectors.keys:
            await self._store.put(key, vectors.to_bytes(self.embedder.name))
        else:
            await self._store.delete(key)

    async def sync(
        self,
        user_id: str,
        texts: Mapping[str, str],
        *,
        prune: bool = True,
    ) -> Vectors:
        """Make the stored vectors match `texts`, embedding only what changed.

        `prune=False` adds without dropping, for warming the index with one
        conversation while the rest of the history is not in hand.
        """
        wanted = {key: text for key, text in texts.items() if text.strip()}
        async with self._lock(user_id):
            current = await self._load(user_id)
            digests = {key: _digest(text) for key, text in wanted.items()}

            keep = [
                i
                for i, key in enumerate(current.keys)
                if (key in digests and current.hashes[i] == digests[key])
                or (not prune and key not in digests)
            ]
            kept_keys = {current.keys[i] for i in keep}
            missing = [key for key in wanted if key not in kept_keys]
            if len(keep) == len(current) and not missing:
                return current

            rows = [current.matrix[keep]] if keep else []
            if missing:
                rows.append(
                    await self.embedder.embed_documents(
                        [wanted[key] for key in missing]
                    )
                )
            updated = Vectors(
                keys=[current.keys[i] for i in keep] + missing,
                hashes=[current.hashes[i] for i in keep]
                + [digests[key] for key in missing],
                matrix=(
                    np.vstack(rows)
                    if rows
                    else np.zeros((0, 0), dtype=np.float32)
                ),
            )
            await self._save(user_id, updated)
            log_event(
                logger,
                "embeddings.synced",
                embedded=len(missing),
                dropped=len(current) - len(keep),
                total=len(updated),
            )
            return updated

    async def keys(self, user_id: str) -> list[str]:
        """Every key with a stored vector, for this user."""
        async with self._lock(user_id):
            return list((await self._load(user_id)).keys)

    async def scores(
        self, user_id: str, query: np.ndarray, keys: Collection[str]
    ) -> dict[str, float]:
        """Cosine similarity of each of `keys` that has a vector to `query`.

        The call retrieval makes, so the file index and pgvector (where the
        database ranks) answer it the same way.
        """
        async with self._lock(user_id):
            vectors = await self._load(user_id)
        wanted = set(keys)
        return {k: s for k, s in vectors.similarities(query).items() if k in wanted}

    async def forget(
        self, user_id: str, *, prefixes: Collection[str]
    ) -> int:
        """Drop every vector whose key starts with one of `prefixes`, now.

        Deletion does not wait for the next query: a vector is a derived copy
        of what the user erased.
        """
        async with self._lock(user_id):
            current = await self._load(user_id)
            keep = [
                i
                for i, key in enumerate(current.keys)
                if not any(key.startswith(p) for p in prefixes)
            ]
            dropped = len(current) - len(keep)
            if dropped:
                await self._save(
                    user_id,
                    Vectors(
                        [current.keys[i] for i in keep],
                        [current.hashes[i] for i in keep],
                        current.matrix[keep],
                    ),
                )
            return dropped
