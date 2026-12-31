"""Health endpoint: liveness plus driver readiness."""

from __future__ import annotations

from fastapi import APIRouter

from app.api.deps import ContainerDep
from app.models.dto import HealthResponse

router = APIRouter(tags=["health"])


@router.get("/health", response_model=HealthResponse)
async def health(container: ContainerDep) -> HealthResponse:
    stt_ready, stt_detail = await container.driver.readiness()
    llm_ready, llm_detail = await container.llm.readiness()
    speech_ready, speech_detail = await container.speech_service.readiness()
    voice_ready, voice_detail = await container.voice_service.readiness()
    settings = container.settings
    storage_ready, storage_detail = True, "json files"
    if container.postgres is not None:
        storage_ready, storage_detail = await container.postgres.readiness()
    embedding_ready, embedding_detail = (
        await container.vectors.embedder.readiness()
        if container.vectors is not None
        else (False, "keyword retrieval only")
    )
    return HealthResponse(
        # The process is up either way; the readiness flags are what tell you
        # whether the pipeline can actually do work.
        status="ok" if (stt_ready and llm_ready) else "degraded",
        app_env=container.settings.app_env,
        transcription_provider=container.settings.transcription_provider,
        transcription_ready=stt_ready,
        transcription_detail=stt_detail,
        llm_provider=container.settings.llm_provider,
        llm_ready=llm_ready,
        llm_detail=llm_detail,
        pipeline_pending_jobs=container.pipeline.pending_jobs,
        embedding_provider=container.settings.embedding_provider,
        embedding_ready=embedding_ready,
        embedding_detail=embedding_detail,
        speech_provider=container.settings.speech_provider,
        speech_ready=speech_ready,
        speech_detail=speech_detail,
        voice_ready=voice_ready,
        voice_detail=voice_detail,
        storage=f"{settings.storage_backend}+{settings.vector_backend}",
        storage_ready=storage_ready,
        storage_detail=storage_detail,
        encryption=container.cipher.describe(),
    )
