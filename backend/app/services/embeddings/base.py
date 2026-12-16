"""The embedder contract."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol, runtime_checkable

import numpy as np


@runtime_checkable
class Embedder(Protocol):
    #: Identifies the vector space. Vectors from two different names are not
    #: comparable, so the index is keyed by it and a model change re-embeds.
    name: str
    dimensions: int

    async def embed_documents(self, texts: Sequence[str]) -> np.ndarray:
        """Unit-length float32 rows, one per text, in order."""
        ...

    async def embed_query(self, text: str) -> np.ndarray:
        """One unit-length float32 vector for a question.

        Separate from `embed_documents` because retrieval models are trained
        asymmetrically: bge expects an instruction in front of the question
        and nothing in front of the passage.
        """
        ...

    async def readiness(self) -> tuple[bool, str]: ...
