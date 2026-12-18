"""Postgres storage: the same `Repository` contract, safe across processes.

Why now (docs/SCALING_AND_HOSTING.md): the JSON store fails at concurrency,
not at size. A second process - two uvicorn workers, or the pipeline worker
split out - and the in-process lock no longer protects anything: last writer
wins, silently. Postgres makes every write a statement, and `add_if_absent`
a real atomic upsert instead of a check-then-write under a Python lock.

## One table, every collection

    records(collection, id, user_id, session_id, seq, data)

Each record is stored whole, as its JSON, **sealed with the owner's key**
(`cipher.for_user(user_id)`): a database dump, a backup or a stray `SELECT`
shows nothing anyone said. Only `user_id` and `session_id` are plain, because
they are what the code filters on (54 and 11 call sites) - opaque ids, never
content. Any other filter (`email`, `push_token`, `status`) is applied after
decryption, which keeps those values sealed too.

`seq` is the insertion order, kept on update. Lists come back in it, as
they do from the JSON store, where replacing a key keeps its place.

## The pool

`psycopg` is installed; `psycopg_pool` is not, and installing a package is
not done without asking. A queue of a few connections, opened on demand and
dropped when broken, used from worker threads, is all this needs.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import queue
import threading
from collections.abc import Callable
from typing import Any, Generic, TypeVar

import psycopg

from app.core.crypto import Cipher, NullCipher
from app.core.logging import get_logger, log_event
from app.repositories.base import ModelT

logger = get_logger(__name__)
T = TypeVar("T")

#: Columns kept in the clear because the code filters on them. Ids only.
PLAIN_COLUMNS = ("user_id", "session_id")

SCHEMA = """
CREATE TABLE IF NOT EXISTS records (
    collection  text        NOT NULL,
    id          text        NOT NULL,
    user_id     text,
    session_id  text,
    seq         bigserial,
    data        bytea       NOT NULL,
    updated_at  timestamptz NOT NULL DEFAULT now(),
    PRIMARY KEY (collection, id)
);
CREATE INDEX IF NOT EXISTS records_user ON records (collection, user_id);
CREATE INDEX IF NOT EXISTS records_session ON records (collection, session_id);
"""


class PostgresStore:
    """A small pool of connections and the schema. One per process.

    Connections are psycopg's plain ones, used from a worker thread
    (`run`). Its async mode refuses Windows' default event loop - measured
    on this machine - and a store that works only under one event loop is a
    store that breaks when uvicorn or the test runner picks another.
    """

    def __init__(self, dsn: str, *, size: int = 4) -> None:
        self._dsn = dsn
        self._size = size
        self._idle: queue.SimpleQueue[psycopg.Connection] = queue.SimpleQueue()
        self._slots = threading.BoundedSemaphore(size)
        self._ready = False
        self._ready_lock = threading.Lock()
        #: Called with every new connection (pgvector registers its type).
        self.on_connect: list[Callable[[psycopg.Connection], None]] = []

    def _new(self) -> psycopg.Connection:
        conn = psycopg.connect(self._dsn, autocommit=True)
        for hook in self.on_connect:
            hook(conn)
        return conn

    def _ensure_schema(self, conn: psycopg.Connection) -> None:
        if self._ready:
            return
        with self._ready_lock:
            if not self._ready:
                conn.execute(SCHEMA)
                self._ready = True

    def _call(self, work: Callable[[psycopg.Connection], T]) -> T:
        with self._slots:
            conn = None
            while conn is None:
                try:
                    candidate = self._idle.get_nowait()
                except queue.Empty:
                    conn = self._new()
                    break
                if not candidate.closed:
                    conn = candidate
            broken = False
            try:
                self._ensure_schema(conn)
                return work(conn)
            except (psycopg.OperationalError, psycopg.InterfaceError):
                broken = True
                raise
            finally:
                if broken or conn.closed:
                    with contextlib.suppress(Exception):
                        conn.close()
                else:
                    self._idle.put(conn)

    async def run(self, work: Callable[[psycopg.Connection], T]) -> T:
        """Run `work(connection)` on a worker thread and return its result."""
        return await asyncio.to_thread(self._call, work)

    async def close(self) -> None:
        while True:
            try:
                conn = self._idle.get_nowait()
            except queue.Empty:
                return
            with contextlib.suppress(Exception):
                conn.close()

    async def readiness(self) -> tuple[bool, str]:
        try:
            row = await self.run(lambda c: c.execute("SHOW server_version").fetchone())
            return True, f"postgres {row[0] if row else '?'}"
        except Exception as exc:  # noqa: BLE001 - reported, not raised
            return False, f"postgres unreachable: {type(exc).__name__}"


def _one(sql: str, params: Any) -> Callable[[psycopg.Connection], Any]:
    return lambda c: c.execute(sql, params).fetchone()


def _all(sql: str, params: Any) -> Callable[[psycopg.Connection], Any]:
    return lambda c: c.execute(sql, params).fetchall()


class PostgresRepository(Generic[ModelT]):
    """`Repository[ModelT]` over the shared `records` table."""

    def __init__(
        self,
        store: PostgresStore,
        collection: str,
        model: type[ModelT],
        *,
        cipher: Cipher | None = None,
    ) -> None:
        self._store = store
        self._collection = collection
        self._model = model
        self._cipher = cipher or NullCipher()

    # --- sealing -------------------------------------------------------------

    def _key(self, user_id: str | None) -> Cipher:
        return self._cipher.for_user(user_id) if user_id else self._cipher

    def _seal(self, record: ModelT) -> tuple[str | None, str | None, bytes]:
        user_id = getattr(record, "user_id", None)
        session_id = getattr(record, "session_id", None)
        payload = record.model_dump_json().encode("utf-8")
        return user_id, session_id, self._key(user_id).seal(payload)

    def _open(self, user_id: str | None, data: bytes) -> ModelT:
        return self._model.model_validate(json.loads(self._key(user_id).open(bytes(data))))

    # --- the contract ----------------------------------------------------------

    async def get(self, record_id: str) -> ModelT | None:
        row = await self._store.run(_one(
            "SELECT user_id, data FROM records WHERE collection = %s AND id = %s",
            (self._collection, record_id),
        ))
        return self._open(row[0], row[1]) if row else None

    async def exists(self, record_id: str) -> bool:
        row = await self._store.run(_one(
            "SELECT 1 FROM records WHERE collection = %s AND id = %s",
            (self._collection, record_id),
        ))
        return row is not None

    async def put(self, record: ModelT) -> ModelT:
        user_id, session_id, data = self._seal(record)
        await self._store.run(lambda c: c.execute(
            """
            INSERT INTO records (collection, id, user_id, session_id, data)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (collection, id) DO UPDATE
            SET user_id = EXCLUDED.user_id, session_id = EXCLUDED.session_id,
                data = EXCLUDED.data, updated_at = now()
            """,
            (self._collection, record.id, user_id, session_id, data),  # type: ignore[attr-defined]
        ))
        return record

    async def add_if_absent(self, record: ModelT) -> tuple[ModelT, bool]:
        """Atomic across processes: the database decides who was first."""
        user_id, session_id, data = self._seal(record)
        created = await self._store.run(_one(
            """
            INSERT INTO records (collection, id, user_id, session_id, data)
            VALUES (%s, %s, %s, %s, %s)
            ON CONFLICT (collection, id) DO NOTHING
            RETURNING 1
            """,
            (self._collection, record.id, user_id, session_id, data),  # type: ignore[attr-defined]
        ))
        if created:
            return record, True
        existing = await self.get(record.id)  # type: ignore[attr-defined]
        if existing is None:  # deleted in between: try once more
            return await self.add_if_absent(record)
        return existing, False

    def _where(self, filters: dict[str, Any]) -> tuple[str, list[Any], dict[str, Any]]:
        clauses = ["collection = %s"]
        params: list[Any] = [self._collection]
        rest: dict[str, Any] = {}
        for field, expected in filters.items():
            if field in PLAIN_COLUMNS:
                if expected is None:
                    clauses.append(f"{field} IS NULL")
                else:
                    clauses.append(f"{field} = %s")
                    params.append(expected)
            elif field == "id":
                clauses.append("id = %s")
                params.append(expected)
            else:
                rest[field] = expected
        return " AND ".join(clauses), params, rest

    async def list(self, **filters: Any) -> list[ModelT]:
        where, params, rest = self._where(filters)
        rows = await self._store.run(_all(
            f"SELECT user_id, data FROM records WHERE {where} ORDER BY seq", params
        ))
        records = [self._open(user_id, data) for user_id, data in rows]
        if rest:
            records = [
                r for r in records
                if all(getattr(r, k, None) == v for k, v in rest.items())
            ]
        return records

    async def delete(self, record_id: str) -> bool:
        row = await self._store.run(_one(
            "DELETE FROM records WHERE collection = %s AND id = %s RETURNING 1",
            (self._collection, record_id),
        ))
        return row is not None

    async def count(self, **filters: Any) -> int:
        where, params, rest = self._where(filters)
        if rest:
            return len(await self.list(**filters))
        row = await self._store.run(_one(
            f"SELECT count(*) FROM records WHERE {where}", params
        ))
        return int(row[0]) if row else 0


async def import_json(
    store: PostgresStore,
    collections: dict[str, tuple[Any, PostgresRepository]],
) -> dict[str, int]:
    """Copy every JSON collection into Postgres, keeping order. Idempotent:
    a record already there is left as it is, so re-running is safe."""
    copied: dict[str, int] = {}
    for name, (json_repo, pg_repo) in collections.items():
        n = 0
        for record in await json_repo.list():
            _, created = await pg_repo.add_if_absent(record)
            n += int(created)
        copied[name] = n
        log_event(logger, "postgres.imported", collection=name, records=n)
    return copied
