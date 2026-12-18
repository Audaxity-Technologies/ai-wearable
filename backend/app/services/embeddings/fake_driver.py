"""A deterministic embedder for tests: hashed bag of words.

Shared words make texts similar and nothing else does, so a test can say
exactly why one row outranks another. It knows no synonyms - that is the real
model's job, and the memory bench's to measure.
"""

from __future__ import annotations

import hashlib
from collections.abc import Sequence

import numpy as np

from app.core.ranking import tokenise

FAKE_DIMENSIONS = 256


def _bucket(token: str) -> int:
    digest = hashlib.blake2b(token.encode("utf-8"), digest_size=4).digest()
    return int.from_bytes(digest, "big") % FAKE_DIMENSIONS


class FakeEmbedder:
    name = "fake:bag-of-words"
    dimensions = FAKE_DIMENSIONS

    def __init__(self) -> None:
        self.documents_embedded = 0

    def _vector(self, text: str) -> np.ndarray:
        vector = np.zeros(FAKE_DIMENSIONS, dtype=np.float32)
        for token in tokenise(text):
            vector[_bucket(token)] += 1.0
        norm = float(np.linalg.norm(vector))
        return vector / norm if norm else vector

    async def embed_documents(self, texts: Sequence[str]) -> np.ndarray:
        self.documents_embedded += len(texts)
        if not texts:
            return np.zeros((0, FAKE_DIMENSIONS), dtype=np.float32)
        return np.stack([self._vector(t) for t in texts])

    async def embed_query(self, text: str) -> np.ndarray:
        return self._vector(text)

    async def readiness(self) -> tuple[bool, str]:
        return True, self.name
