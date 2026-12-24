"""What a free host needs: vectors without torch, audio without a disk."""

from __future__ import annotations

import json

import httpx
import numpy as np
import pytest

from app.config import Settings
from app.core.crypto import NullCipher
from app.core.errors import NotFoundError
from app.services.embeddings.factory import build_embedder
from app.services.embeddings.gemini_driver import GeminiEmbedder, GeminiEmbedderError
from tests.test_repository_contract import DSN, needs_postgres


def _transport(seen: list[dict], status: int = 200) -> httpx.MockTransport:
    def answer(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append({"url": str(request.url), "key": request.headers.get("x-goog-api-key"), **body})
        return httpx.Response(status, json={"embeddings": [
            {"values": [3.0, 4.0] + [0.0] * 766} for _ in body["requests"]]})
    return httpx.MockTransport(answer)


async def test_vectors_are_unit_length_and_tasks_differ():
    seen: list[dict] = []
    embedder = GeminiEmbedder(api_key="k", transport=_transport(seen))
    docs = await embedder.embed_documents(["a"] * 150)
    query = await embedder.embed_query("q")
    assert docs.shape == (150, 768) and np.allclose(np.linalg.norm(docs, axis=1), 1)
    assert np.isclose(np.linalg.norm(query), 1)
    assert [len(s["requests"]) for s in seen] == [100, 50, 1]
    assert {s["requests"][0]["taskType"] for s in seen} == {"RETRIEVAL_DOCUMENT", "RETRIEVAL_QUERY"}
    assert seen[0]["key"] == "k" and "key=" not in seen[0]["url"]


async def test_a_failure_says_so_rather_than_returning_nothing():
    embedder = GeminiEmbedder(api_key="k", transport=_transport([], status=429))
    with pytest.raises(GeminiEmbedderError):
        await embedder.embed_query("q")
    assert not (await GeminiEmbedder(api_key="").readiness())[0]


def test_the_setting_chooses_it():
    embedder = build_embedder(Settings(embedding_provider="gemini", gemini_api_key="k", _env_file=None))
    assert isinstance(embedder, GeminiEmbedder) and embedder.name == "gemini:gemini-embedding-001:768"


@needs_postgres
async def test_audio_in_the_database_round_trips():
    from app.repositories.blob import PostgresBlobStore
    from app.repositories.postgres import PostgresStore

    store = PostgresStore(DSN)
    blobs = PostgresBlobStore(store, cipher=NullCipher())
    key = "u-test/s/g.m4a"
    try:
        await blobs.put(key, b"abc")
        await blobs.put(key, b"abcd")
        assert await blobs.get(key) == b"abcd" and await blobs.size(key) == 4
        assert await blobs.delete(key) and not await blobs.exists(key)
        with pytest.raises(NotFoundError):
            await blobs.get(key)
    finally:
        await blobs.delete(key)
        await store.close()
