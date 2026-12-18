"""Vectors in Postgres with pgvector: the file index's contract, ranked in SQL.

Same `sync`, `forget` and `scores` as `VectorIndex`, so retrieval does not
know which it has. The difference is where the work happens:

- the file index rewrites one per-user file on every change and scores in
  numpy; this one writes only the rows that changed, and a second process
  sees them at once;
- `scores` is one statement: the candidate keys go in, `1 - (embedding <=>
  query)` comes out. Retrieval is filter-first (the candidates are already
  narrowed), so it is an exact scan over a few hundred rows - no approximate
  index is needed for one person (design doc: 10^4-10^5 vectors a year).

## What is given up, said plainly

The file index seals each user's vectors with that user's key. pgvector
cannot search what it cannot read, so here the vectors are stored in the
clear, and a vector can be inverted to a rough paraphrase of its text. The
text itself never enters this table - only the key, a hash of the text, and
the vector. That makes the database's own protection (disk encryption, no
public listener, its own credentials) part of the privacy story, and is why
this is a setting, not the default.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping

import numpy as np
import psycopg
from pgvector.psycopg import register_vector

from app.core.logging import get_logger, log_event
from app.repositories.postgres import PostgresStore
from app.services.embeddings.base import Embedder
from app.services.embeddings.index import _digest, _slug

logger = get_logger(__name__)

SCHEMA = """
CREATE EXTENSION IF NOT EXISTS vector;
CREATE TABLE IF NOT EXISTS vectors (
    user_id    text   NOT NULL,
    model      text   NOT NULL,
    key        text   NOT NULL,
    digest     text   NOT NULL,
    embedding  vector NOT NULL,
    PRIMARY KEY (user_id, model, key)
);
"""


class PgVectorIndex:
    def __init__(self, *, embedder: Embedder, store: PostgresStore) -> None:
        self.embedder = embedder
        self._store = store
        self._model = _slug(embedder.name)
        self._ready = False
        store.on_connect.append(self._register)

    @staticmethod
    def _register(conn: psycopg.Connection) -> None:
        try:
            register_vector(conn)
        except psycopg.ProgrammingError:
            pass  # the extension is not created yet; _schema registers it

    async def _schema(self) -> None:
        if self._ready:
            return

        def create(conn: psycopg.Connection) -> None:
            conn.execute(SCHEMA)
            register_vector(conn)

        await self._store.run(create)
        self._ready = True

    async def sync(
        self, user_id: str, texts: Mapping[str, str], *, prune: bool = True
    ) -> int:
        """Make the stored vectors match `texts`; returns how many it embedded."""
        await self._schema()
        wanted = {k: t for k, t in texts.items() if t.strip()}
        digests = {k: _digest(t) for k, t in wanted.items()}
        rows = await self._store.run(lambda c: c.execute(
            "SELECT key, digest FROM vectors WHERE user_id = %s AND model = %s",
            (user_id, self._model),
        ).fetchall())
        have = dict(rows)
        stale = [k for k in have if (k in digests and have[k] != digests[k])
                 or (prune and k not in digests)]
        missing = [k for k in wanted if have.get(k) != digests[k]]
        if not stale and not missing:
            return 0
        matrix = (
            await self.embedder.embed_documents([wanted[k] for k in missing])
            if missing else np.zeros((0, 0), dtype=np.float32)
        )
        rows_in = [
            (user_id, self._model, k, digests[k], np.asarray(matrix[i], dtype=np.float32))
            for i, k in enumerate(missing)
        ]

        def write(conn: psycopg.Connection) -> None:
            with conn.transaction():
                if stale:
                    conn.execute(
                        "DELETE FROM vectors WHERE user_id = %s AND model = %s"
                        " AND key = ANY(%s)",
                        (user_id, self._model, stale),
                    )
                if rows_in:
                    with conn.cursor() as cur:
                        cur.executemany(
                            """
                            INSERT INTO vectors (user_id, model, key, digest, embedding)
                            VALUES (%s, %s, %s, %s, %s)
                            ON CONFLICT (user_id, model, key) DO UPDATE
                            SET digest = EXCLUDED.digest, embedding = EXCLUDED.embedding
                            """,
                            rows_in,
                        )

        await self._store.run(write)
        log_event(logger, "embeddings.synced", embedded=len(missing),
                  dropped=len([k for k in stale if k not in missing]), store="pgvector")
        return len(missing)

    async def keys(self, user_id: str) -> list[str]:
        """Every key with a stored vector, for this user."""
        await self._schema()
        rows = await self._store.run(lambda c: c.execute(
            "SELECT key FROM vectors WHERE user_id = %s AND model = %s ORDER BY key",
            (user_id, self._model),
        ).fetchall())
        return [r[0] for r in rows]

    async def scores(
        self, user_id: str, query: np.ndarray, keys: Collection[str]
    ) -> dict[str, float]:
        await self._schema()
        keys = list(keys)
        if not keys:
            return {}
        q = np.asarray(query, dtype=np.float32)
        rows = await self._store.run(lambda c: c.execute(
            """
            SELECT key, 1 - (embedding <=> %s) FROM vectors
            WHERE user_id = %s AND model = %s AND key = ANY(%s)
            """,
            (q, user_id, self._model, keys),
        ).fetchall())
        return {k: float(s) for k, s in rows}

    async def forget(self, user_id: str, *, prefixes: Collection[str]) -> int:
        await self._schema()
        if not prefixes:
            return 0
        # Keys contain "_" (LIKE's any-character), so escape before matching.
        patterns = [
            p.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
            for p in prefixes
        ]
        rows = await self._store.run(lambda c: c.execute(
            "DELETE FROM vectors WHERE user_id = %s AND key LIKE ANY(%s) RETURNING 1",
            (user_id, patterns),
        ).fetchall())
        return len(rows)

    async def readiness(self) -> tuple[bool, str]:
        try:
            await self._schema()
            return True, "pgvector"
        except Exception as exc:  # noqa: BLE001
            return False, f"pgvector unavailable: {type(exc).__name__}"
