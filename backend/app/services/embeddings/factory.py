"""Embedder selection from configuration."""

from __future__ import annotations

from app.config import Settings
from app.services.embeddings.base import Embedder
from app.services.embeddings.fake_driver import FakeEmbedder
from app.services.embeddings.local_driver import LocalEmbedder


def build_embedder(settings: Settings) -> Embedder | None:
    """`None` means keyword retrieval only, which is a supported mode."""
    provider = settings.embedding_provider
    if provider == "local":
        return LocalEmbedder(
            model=settings.embedding_model,
            query_prefix=settings.embedding_query_prefix,
            local_files_only=not settings.embedding_allow_download,
        )
    if provider == "fake":
        return FakeEmbedder()
    return None
