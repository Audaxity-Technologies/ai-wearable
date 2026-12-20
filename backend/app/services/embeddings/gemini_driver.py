"""Sentence vectors from Gemini, for a server too small for torch.

The local model needs torch, about 400 MB of memory once loaded. A free host
has 512 MB in all, so there the vectors come from Gemini's embedding API:
REST over httpx, the same key as everything else, nothing to install.

Two rules the API sets and this follows:

- the question and the passages are embedded as different tasks, which is
  what lets a short question land near the long sentence that answers it;
- below the full 3072 dimensions the vectors are no longer unit length, so
  they are normalised here (retrieval compares them by dot product).
"""

from __future__ import annotations

from collections.abc import Sequence

import httpx
import numpy as np

from app.core.logging import get_logger, log_event

logger = get_logger(__name__)

#: The most texts one batch request may carry.
BATCH = 100


class GeminiEmbedderError(RuntimeError):
    pass


class GeminiEmbedder:
    def __init__(
        self,
        *,
        api_key: str,
        model: str = "gemini-embedding-001",
        dimensions: int = 768,
        base_url: str = "https://generativelanguage.googleapis.com/v1beta",
        timeout_s: float = 30.0,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._api_key = api_key
        self._model = model
        self.dimensions = dimensions
        # The size is part of the name: vectors of two sizes cannot be compared.
        self.name = f"gemini:{model}:{dimensions}"
        self._base_url = base_url.rstrip("/")
        self._timeout_s = timeout_s
        self._transport = transport

    async def embed_documents(self, texts: Sequence[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dimensions), dtype=np.float32)
        rows: list[np.ndarray] = []
        for start in range(0, len(texts), BATCH):
            rows.append(
                await self._embed(texts[start : start + BATCH], "RETRIEVAL_DOCUMENT")
            )
        return np.vstack(rows)

    async def embed_query(self, text: str) -> np.ndarray:
        return (await self._embed([text], "RETRIEVAL_QUERY"))[0]

    async def readiness(self) -> tuple[bool, str]:
        if not self._api_key:
            return False, "GEMINI_API_KEY is not set"
        return True, f"{self.name} (over the API)"

    async def _embed(self, texts: Sequence[str], task: str) -> np.ndarray:
        if not self._api_key:
            raise GeminiEmbedderError("GEMINI_API_KEY is not set")
        model = f"models/{self._model}"
        payload = {
            "requests": [
                {
                    "model": model,
                    "content": {"parts": [{"text": text or " "}]},
                    "taskType": task,
                    "outputDimensionality": self.dimensions,
                }
                for text in texts
            ]
        }
        try:
            async with httpx.AsyncClient(
                timeout=self._timeout_s, transport=self._transport
            ) as client:
                response = await client.post(
                    f"{self._base_url}/{model}:batchEmbedContents",
                    headers={"x-goog-api-key": self._api_key},
                    json=payload,
                )
        except httpx.HTTPError as exc:
            raise GeminiEmbedderError(f"Gemini embedding request failed: {exc}") from exc
        if response.status_code != httpx.codes.OK:
            log_event(logger, "embeddings.gemini.error", status=response.status_code)
            raise GeminiEmbedderError(
                f"Gemini returned {response.status_code}: {response.text[:300]}"
            )
        try:
            values = [row["values"] for row in response.json()["embeddings"]]
        except (KeyError, TypeError, ValueError) as exc:
            raise GeminiEmbedderError("Unexpected Gemini embedding response") from exc
        if len(values) != len(texts):
            raise GeminiEmbedderError("Gemini returned the wrong number of vectors")
        matrix = np.asarray(values, dtype=np.float32)
        norms = np.linalg.norm(matrix, axis=1, keepdims=True)
        return matrix / np.where(norms == 0, 1.0, norms)
