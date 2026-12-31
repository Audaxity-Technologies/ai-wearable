"""One contract, every store: the JSON files and Postgres must not differ.

The scaling doc's first cheap step: "one set of tests, run twice, once per
implementation", so a difference in `list(**filters)` semantics is found
here and not in production. The Postgres runs need TEST_DATABASE_URL
(`python scripts/setup_postgres.py` writes it) and are skipped without it.
"""

from __future__ import annotations

import asyncio
import base64
import os
from collections.abc import AsyncIterator
from pathlib import Path

import pytest

from app.core.crypto import build_cipher
from app.core.time_utils import utc_now
from app.models.domain import Session
from app.models.utterances import Utterance
from app.repositories.json_repo import JsonRepository
from app.repositories.postgres import PostgresRepository, PostgresStore

KEY = base64.b64encode(b"k" * 32).decode()


def _test_dsn() -> str:
    return os.environ.get("TEST_DATABASE_URL") or _from_env_file()


def _from_env_file() -> str:
    env = Path(__file__).resolve().parents[1] / ".env"
    if not env.exists():
        return ""
    for line in env.read_text(encoding="utf-8").splitlines():
        if line.startswith("TEST_DATABASE_URL="):
            return line.split("=", 1)[1].strip()
    return ""


DSN = _test_dsn()
needs_postgres = pytest.mark.skipif(not DSN, reason="TEST_DATABASE_URL not set")


async def _wipe(store: PostgresStore) -> None:
    def wipe(conn) -> None:
        conn.execute("TRUNCATE records")
        conn.execute("DROP TABLE IF EXISTS vectors")
    await store.run(wipe)


@pytest.fixture(params=["json", pytest.param("postgres", marks=needs_postgres)])
async def repo(request, tmp_path: Path) -> AsyncIterator:
    cipher = build_cipher(KEY)
    if request.param == "json":
        yield JsonRepository(tmp_path / "sessions.json", Session, cipher=cipher)
        return
    store = PostgresStore(DSN)
    await _wipe(store)
    yield PostgresRepository(store, "sessions", Session, cipher=cipher)
    await _wipe(store)
    await store.close()


def _session(**kw) -> Session:
    return Session(**{"user_id": "u1", "tz": "UTC", "started_at": utc_now(), **kw})


async def test_put_get_and_replace(repo) -> None:
    s = _session(title="first")
    await repo.put(s)
    assert (await repo.get(s.id)).title == "first"
    s.title = "second"
    await repo.put(s)
    assert (await repo.get(s.id)).title == "second"
    assert await repo.count() == 1


async def test_missing_is_none_and_delete_says_whether_it_did(repo) -> None:
    assert await repo.get("nope") is None
    assert not await repo.exists("nope")
    s = await repo.put(_session())
    assert await repo.exists(s.id)
    assert await repo.delete(s.id) is True
    assert await repo.delete(s.id) is False


async def test_add_if_absent_never_replaces(repo) -> None:
    first = _session(title="original")
    assert (await repo.add_if_absent(first))[1] is True
    dup = _session(title="overwrite")
    dup.id = first.id
    kept, created = await repo.add_if_absent(dup)
    assert created is False and kept.title == "original"


async def test_lists_keep_insertion_order_through_updates(repo) -> None:
    rows = [await repo.put(_session(title=str(i))) for i in range(4)]
    rows[1].title = "updated"
    await repo.put(rows[1])
    assert [r.title for r in await repo.list()] == ["0", "updated", "2", "3"]


async def test_filters_on_plain_and_sealed_fields_agree(repo) -> None:
    await repo.put(_session(user_id="u1", title="a"))
    await repo.put(_session(user_id="u2", title="b"))
    await repo.put(_session(user_id="u1", title="c", language="hi"))
    assert {r.title for r in await repo.list(user_id="u1")} == {"a", "c"}
    assert [r.title for r in await repo.list(user_id="u1", language="hi")] == ["c"]
    assert await repo.count(user_id="u1") == 2
    assert await repo.count(language="hi") == 1
    assert await repo.list(user_id="nobody") == []


# --- Postgres only -----------------------------------------------------------


@needs_postgres
async def test_what_is_stored_is_sealed_with_the_owners_key() -> None:
    store = PostgresStore(DSN)
    await _wipe(store)
    repo = PostgresRepository(store, "sessions", Session, cipher=build_cipher(KEY))
    await repo.put(_session(user_id="u1", title="Investor pitch with Pulkit"))
    user_id, data = await store.run(
        lambda c: c.execute("SELECT user_id, data FROM records").fetchone())
    assert user_id == "u1"
    assert b"Pulkit" not in bytes(data) and b"Investor" not in bytes(data)
    # Another user's key cannot open it.
    other = build_cipher(KEY).for_user("u2")
    with pytest.raises(Exception):  # noqa: B017 - any refusal will do
        other.open(bytes(data))
    await _wipe(store)
    await store.close()


@needs_postgres
async def test_two_processes_adding_the_same_record_create_it_once() -> None:
    """Trigger 1 in the scaling doc: two writers. Separate pools stand in
    for separate processes - the lock that protects JSON cannot help."""
    a, b = PostgresStore(DSN), PostgresStore(DSN)
    await _wipe(a)
    ra = PostgresRepository(a, "sessions", Session)
    rb = PostgresRepository(b, "sessions", Session)
    first = _session(title="from a")
    second = _session(title="from b")
    second.id = first.id
    results = await asyncio.gather(*(
        (ra if i % 2 else rb).add_if_absent(first if i % 2 else second)
        for i in range(20)
    ))
    assert sum(created for _, created in results) == 1
    assert len({r.title for r, _ in results}) == 1
    assert await ra.count() == 1
    await _wipe(a)
    await a.close()
    await b.close()


@needs_postgres
async def test_a_utterance_list_by_session_uses_the_plain_column() -> None:
    store = PostgresStore(DSN)
    await _wipe(store)
    repo = PostgresRepository(store, "utterances", Utterance)
    now = utc_now()
    for sid in ("s1", "s1", "s2"):
        await repo.put(Utterance(user_id="u1", session_id=sid, segment_id="g", seq=0,
                                 text="x", started_at=now, ended_at=now))
    assert len(await repo.list(session_id="s1")) == 2
    await _wipe(store)
    await store.close()


# --- vectors: pgvector must score as the file index does ----------------------


@needs_postgres
async def test_pgvector_scores_match_the_file_index(tmp_path: Path) -> None:
    from app.repositories.blob import LocalBlobStore
    from app.services.embeddings.fake_driver import FakeEmbedder
    from app.services.embeddings.index import VectorIndex
    from app.services.embeddings.pg_index import PgVectorIndex

    texts = {"s:a_1": "the enclosure supplier", "u:a_1:x": "launch in june",
             "m:b": "pricing at seven ninety nine"}
    store = PostgresStore(DSN)
    await _wipe(store)
    pg = PgVectorIndex(embedder=FakeEmbedder(), store=store)
    file = VectorIndex(embedder=FakeEmbedder(), store=LocalBlobStore(tmp_path / "v"))
    assert await pg.sync("u1", texts) == 3
    assert await pg.sync("u1", texts) == 0  # nothing changed, nothing embedded
    await file.sync("u1", texts)
    query = await FakeEmbedder().embed_query("who makes the enclosure")
    got = await pg.scores("u1", query, texts.keys())
    want = await file.scores("u1", query, texts.keys())
    assert got.keys() == want.keys()
    assert all(abs(got[k] - want[k]) < 1e-5 for k in want)
    # Only the asked-for keys, and only this user's.
    assert set(await pg.scores("u1", query, ["m:b"])) == {"m:b"}
    assert await pg.scores("u2", query, texts.keys()) == {}

    # A changed text is re-embedded; a vanished one is pruned.
    assert await pg.sync("u1", {**texts, "m:b": "pricing at four ninety nine"}) == 1
    assert await pg.sync("u1", {"m:b": "pricing at four ninety nine"}) == 0
    assert set(await pg.scores("u1", query, texts.keys())) == {"m:b"}

    # prune=False adds without dropping.
    await pg.sync("u1", {"s:c": "new"}, prune=False)
    assert set(await pg.scores("u1", query, ["m:b", "s:c"])) == {"m:b", "s:c"}
    await _wipe(store)
    await store.close()


@needs_postgres
async def test_pgvector_forget_takes_a_prefix_literally() -> None:
    from app.services.embeddings.fake_driver import FakeEmbedder
    from app.services.embeddings.pg_index import PgVectorIndex

    store = PostgresStore(DSN)
    await _wipe(store)
    pg = PgVectorIndex(embedder=FakeEmbedder(), store=store)
    # "_" is LIKE's any-character: "u:a_1:" must not also match "u:aX1:".
    await pg.sync("u1", {"u:a_1:x": "one", "u:aX1:y": "two", "s:a_1": "three"})
    assert await pg.forget("u1", prefixes=["u:a_1:"]) == 1
    query = await FakeEmbedder().embed_query("one")
    assert set(await pg.scores("u1", query, ["u:a_1:x", "u:aX1:y", "s:a_1"])) == {
        "u:aX1:y", "s:a_1"}
    await _wipe(store)
    await store.close()


@needs_postgres
async def test_the_migration_copies_once_and_keeps_order(tmp_path: Path) -> None:
    from app.repositories.postgres import import_json

    cipher = build_cipher(KEY)
    source = JsonRepository(tmp_path / "sessions.json", Session, cipher=cipher)
    for i in range(3):
        await source.put(_session(title=str(i)))
    store = PostgresStore(DSN)
    await _wipe(store)
    target = PostgresRepository(store, "sessions", Session, cipher=cipher)
    assert await import_json(store, {"sessions": (source, target)}) == {"sessions": 3}
    assert await import_json(store, {"sessions": (source, target)}) == {"sessions": 0}
    assert [s.title for s in await target.list()] == ["0", "1", "2"]
    await _wipe(store)
    await store.close()
