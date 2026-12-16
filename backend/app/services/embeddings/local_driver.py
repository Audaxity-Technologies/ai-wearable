"""Embeddings computed on this machine with sentence-transformers.

The default model is `BAAI/bge-small-en-v1.5`: 33M parameters, 384
dimensions, about 130 MB, fast enough on a laptop CPU. It won the memory
bench (hit@3 0.92 against 0.74 for keyword ranking; paraphrased questions
0.80 against 0.30). English-only is acceptable because transcripts arrive in
English: the STT runs in translate mode (see STT_LANGUAGE_DECISION.md).

## Never downloads by itself

`local_files_only` defaults to true. A server that fetches 130 MB the first
time someone asks a question is a server whose first answer takes a minute and
whose network use nobody approved. Fetch the model once, deliberately; until
then readiness says so and retrieval runs on keywords alone.

## Off the event loop

Importing torch takes ~20 s and encoding is CPU-bound, so loading and every
encode run in a worker thread. The model loads on first use, not at startup:
the API comes up at once and the first semantic query pays the load.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from typing import Any

import numpy as np

from app.core.logging import get_logger, log_event

logger = get_logger(__name__)

BATCH = 64


class LocalEmbedder:
    def __init__(
        self,
        *,
        model: str,
        query_prefix: str = "",
        local_files_only: bool = True,
    ) -> None:
        self.name = f"local:{model}"
        self.dimensions = 0  # known once loaded
        self._model_id = model
        self._prefix = query_prefix
        self._local_only = local_files_only
        self._model: Any = None
        self._error: str | None = None
        self._lock = asyncio.Lock()

    async def _load(self) -> Any:
        if self._model is not None:
            return self._model
        if self._error is not None:
            raise RuntimeError(self._error)
        async with self._lock:
            if self._model is None and self._error is None:
                try:
                    self._model = await asyncio.to_thread(self._load_sync)
                    self.dimensions = int(
                        self._model.get_sentence_embedding_dimension()
                    )
                    log_event(
                        logger, "embeddings.loaded",
                        model=self._model_id, dimensions=self.dimensions,
                    )
                except Exception as error:  # noqa: BLE001 - reported, not hidden
                    self._error = (
                        f"{self._model_id} unavailable: "
                        f"{type(error).__name__}: {error}"
                    )
                    log_event(logger, "embeddings.unavailable", error=self._error)
        if self._model is None:
            raise RuntimeError(self._error or "embedding model failed to load")
        return self._model

    def _load_sync(self) -> Any:
        from sentence_transformers import SentenceTransformer

        return SentenceTransformer(
            self._model_id, device="cpu", local_files_only=self._local_only
        )

    async def embed_documents(self, texts: Sequence[str]) -> np.ndarray:
        model = await self._load()
        if not texts:
            return np.zeros((0, self.dimensions), dtype=np.float32)
        rows = await asyncio.to_thread(
            model.encode,
            list(texts),
            batch_size=BATCH,
            normalize_embeddings=True,
            show_progress_bar=False,
        )
        return np.asarray(rows, dtype=np.float32)

    async def embed_query(self, text: str) -> np.ndarray:
        model = await self._load()
        row = await asyncio.to_thread(
            model.encode,
            [self._prefix + text],
            normalize_embeddings=True,
            show_progress_bar=False,
        )
        return np.asarray(row[0], dtype=np.float32)

    async def readiness(self) -> tuple[bool, str]:
        if self._error is not None:
            return False, self._error
        if self._model is None:
            return True, f"{self.name} (loads on first query)"
        return True, f"{self.name} ({self.dimensions}d)"
