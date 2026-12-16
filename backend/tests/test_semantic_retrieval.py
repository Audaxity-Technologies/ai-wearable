"""P1: semantic retrieval, its vector index, and its failure modes.

The real model is measured by `evals/memory_bench/`; these use embedders
whose behaviour is known exactly, so each test says *why* a row ranks.
"""

from __future__ import annotations

import base64
import datetime as dt
import os
from collections.abc import Sequence
from pathlib import Path

import numpy as np
import pytest
from httpx import AsyncClient

from app.container import Container
from app.core.crypto import build_cipher
from app.core.ranking import tokenise
from app.models.analysis import ConversationAnalysis
from app.models.ask import SourceKind
from app.models.domain import Segment, Session, TranscriptSpan
from app.models.memory import Memory
from app.models.tasks import Task
from app.models.utterances import Utterance
from app.repositories.blob import LocalBlobStore
from app.repositories.json_repo import JsonRepository
from app.services.embeddings.fake_driver import FakeEmbedder
from app.services.embeddings.index import VectorIndex, Vectors, vector_key
from app.services.retrieval import RetrievalService
from app.services.utterances import UtteranceService
from tests.test_api_utterances import _record

USER = "u-1"


class SynonymEmbedder(FakeEmbedder):
    """Sees one concept - being unwell - under any of its words.

    "ill" and "burnout" share no letters, so keyword ranking cannot connect
    them; this embedder places both on the same axis and everything else at
    zero. A stand-in for meaning whose every similarity is known: 1.0 for a
    sentence about being unwell, 0.0 otherwise.
    """

    SAME = frozenset({"ill", "sick", "burnout", "fever", "unwell"})

    def _vector(self, text: str) -> np.ndarray:
        concept = " ".join(
            "sick" for token in tokenise(text) if token in self.SAME
        )
        return super()._vector(concept)


class BrokenEmbedder(FakeEmbedder):
    name = "broken"

    async def embed_documents(self, texts: Sequence[str]) -> np.ndarray:
        raise RuntimeError("model not cached")


def _key() -> str:
    return base64.b64encode(os.urandom(32)).decode()


def _index(tmp_path: Path, embedder: FakeEmbedder | None = None) -> VectorIndex:
    return VectorIndex(
        embedder=embedder or FakeEmbedder(),
        store=LocalBlobStore(tmp_path / "vectors", cipher=build_cipher(_key())),
    )


# --- the index -----------------------------------------------------------


async def test_only_new_or_changed_text_is_embedded(tmp_path: Path) -> None:
    embedder = FakeEmbedder()
    index = _index(tmp_path, embedder)

    await index.sync(USER, {"a": "the enclosure supplier", "b": "launch in june"})
    assert embedder.documents_embedded == 2

    await index.sync(USER, {"a": "the enclosure supplier", "b": "launch in june"})
    assert embedder.documents_embedded == 2  # nothing changed

    vectors = await index.sync(
        USER, {"a": "the enclosure supplier", "b": "launch in august"}
    )
    assert embedder.documents_embedded == 3  # only the edited text
    assert sorted(vectors.keys) == ["a", "b"]


async def test_text_no_longer_retrievable_loses_its_vector(tmp_path: Path) -> None:
    index = _index(tmp_path)
    await index.sync(USER, {"a": "one", "b": "two"})
    vectors = await index.sync(USER, {"a": "one"})
    assert vectors.keys == ["a"]


async def test_warming_one_conversation_keeps_the_rest(tmp_path: Path) -> None:
    index = _index(tmp_path)
    await index.sync(USER, {"a": "one"})
    vectors = await index.sync(USER, {"b": "two"}, prune=False)
    assert sorted(vectors.keys) == ["a", "b"]


async def test_forget_drops_by_prefix_immediately(tmp_path: Path) -> None:
    index = _index(tmp_path)
    await index.sync(
        USER,
        {
            vector_key("u", "s1", "x"): "said in s1",
            vector_key("s", "s1"): "summary of s1",
            vector_key("u", "s10", "y"): "said in s10",
        },
    )
    dropped = await index.forget(
        USER, prefixes=[vector_key("u", "s1") + ":", vector_key("s", "s1")]
    )
    assert dropped == 2
    vectors = await index.sync(USER, {}, prune=False)
    # s10 shares the prefix "s1" as text; the trailing colon keeps it.
    assert vectors.keys == [vector_key("u", "s10", "y")]


async def test_vectors_survive_a_restart_and_are_sealed(tmp_path: Path) -> None:
    key = _key()
    store = LocalBlobStore(tmp_path / "vectors", cipher=build_cipher(key))
    first = VectorIndex(embedder=FakeEmbedder(), store=store)
    await first.sync(USER, {"a": "the wifi password is lumen"})

    files = list((tmp_path / "vectors").rglob("*.bin"))
    assert len(files) == 1
    raw = files[0].read_bytes()
    assert b"lumen" not in raw and b'"keys"' not in raw  # encrypted, header too

    embedder = FakeEmbedder()
    second = VectorIndex(
        embedder=embedder,
        store=LocalBlobStore(tmp_path / "vectors", cipher=build_cipher(key)),
    )
    vectors = await second.sync(USER, {"a": "the wifi password is lumen"})
    assert vectors.keys == ["a"]
    assert embedder.documents_embedded == 0  # read back, not recomputed


async def test_another_models_vectors_are_never_compared() -> None:
    vectors = Vectors(["a"], ["h"], np.ones((1, 4), dtype=np.float32))
    assert len(Vectors.from_bytes(vectors.to_bytes("model-a"), "model-b")) == 0


# --- retrieval -----------------------------------------------------------


async def _seed(tmp_path: Path) -> dict:
    repos = {
        "sessions": JsonRepository(tmp_path / "s.json", Session),
        "analyses": JsonRepository(tmp_path / "a.json", ConversationAnalysis),
        "memories": JsonRepository(tmp_path / "m.json", Memory),
        "tasks": JsonRepository(tmp_path / "t.json", Task),
        "utterances": JsonRepository(tmp_path / "u.json", Utterance),
    }
    conversations = {
        "doctor": ("Apollo Clinic visit", [
            "Your blood pressure is high for your age.",
            "This is burnout, you need seven hours of sleep.",
            "Take five days of complete rest.",
        ]),
        "standup": ("Monday standup", [
            "The enclosure samples arrived on Friday.",
            "Battery drain is down to seven percent an hour.",
        ]),
    }
    started = dt.datetime(2026, 5, 11, 11, tzinfo=dt.UTC)
    service = UtteranceService(utterances=repos["utterances"])
    for sid, (title, lines) in conversations.items():
        session = Session(id=sid, user_id=USER, tz="UTC", started_at=started,
                          transcript="\n".join(lines))
        await repos["sessions"].put(session)
        await repos["analyses"].put(
            ConversationAnalysis(id=sid, session_id=sid, title=title)
        )
        segment = Segment(
            id=f"seg-{sid}", session_id=sid, user_id=USER, seq=0,
            started_at=started, duration_s=30.0, mime_type="audio/m4a",
            size_bytes=1, blob_key=f"b-{sid}",
            spans=[TranscriptSpan(start_s=i * 10.0, end_s=i * 10.0 + 8.0, text=t)
                   for i, t in enumerate(lines)],
        )
        await service.rebuild_for_session(session, [segment])
    return repos


async def test_a_question_sharing_no_word_finds_its_sentence(
    tmp_path: Path,
) -> None:
    repos = await _seed(tmp_path)
    question = "When did I get ill?"

    keywords_only = RetrievalService(**repos)
    assert (await keywords_only.retrieve(question, user_id=USER)).items == []

    semantic = RetrievalService(
        **repos, vectors=_index(tmp_path, SynonymEmbedder())
    )
    result = await semantic.retrieve(question, user_id=USER)
    top = result.items[0]
    assert top.kind is SourceKind.CONVERSATION and top.id == "doctor"
    assert top.similarity is not None and top.similarity > 0
    # The sentence that matched is the first quote: the answer is grounded
    # in what was said, not in a summary of it.
    assert top.quotes[0] == "This is burnout, you need seven hours of sleep."
    assert top.matched_terms == []  # and it does not pretend a word matched


async def test_an_unrelated_question_pads_nothing_in(tmp_path: Path) -> None:
    repos = await _seed(tmp_path)
    service = RetrievalService(**repos, vectors=_index(tmp_path, SynonymEmbedder()))
    result = await service.retrieve("Which car did I buy?", user_id=USER)
    assert result.items == []


async def test_exact_words_still_rank_and_still_explain(tmp_path: Path) -> None:
    repos = await _seed(tmp_path)
    service = RetrievalService(**repos, vectors=_index(tmp_path))
    result = await service.retrieve("battery drain", user_id=USER)
    assert result.items[0].id == "standup"
    assert set(result.items[0].matched_terms) >= {"battery", "drain"}


async def test_a_broken_model_degrades_to_keywords(tmp_path: Path) -> None:
    repos = await _seed(tmp_path)
    service = RetrievalService(**repos, vectors=_index(tmp_path, BrokenEmbedder()))
    result = await service.retrieve("battery drain", user_id=USER)
    assert result.items[0].id == "standup"
    assert result.items[0].similarity is None


# --- end to end ------------------------------------------------------------


async def test_the_pipeline_warms_and_deletion_forgets(
    client: AsyncClient, container: Container
) -> None:
    assert container.vectors is not None
    session_id = await _record(client, container)

    stored = await container.vectors.sync("dev-user", {}, prune=False)
    prefix = vector_key("u", session_id) + ":"
    assert any(k.startswith(prefix) for k in stored.keys)

    response = await client.delete(
        f"/v1/sessions/{session_id}", params={"user_id": "dev-user"}
    )
    assert response.status_code == 204
    stored = await container.vectors.sync("dev-user", {}, prune=False)
    assert not any(session_id in k for k in stored.keys)


async def test_health_says_whether_retrieval_is_semantic(
    client: AsyncClient,
) -> None:
    body = (await client.get("/v1/health")).json()
    assert body["embedding_provider"] == "fake"
    assert body["embedding_ready"] is True


@pytest.mark.parametrize("provider", ["none"])
def test_none_is_keyword_retrieval_not_an_error(provider: str) -> None:
    from app.config import Settings
    from app.services.embeddings.factory import build_embedder

    assert build_embedder(Settings(embedding_provider=provider)) is None


async def test_the_server_starts_and_warms_the_model(settings) -> None:
    """Runs the real startup hook, which the `client` fixture bypasses.

    It exists because a misplaced decorator once left the API unable to start
    while every other test passed.
    """
    from app.main import create_app, lifespan

    app = create_app(settings)
    async with lifespan(app):
        ready, _ = await app.state.container.vectors.embedder.readiness()
    assert ready
