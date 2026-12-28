"""FastAPI application.

Run with exactly one worker: the JSON repository is single-process safe only
(see docs/ARCHITECTURE.md §2).

    uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
"""

from __future__ import annotations

import asyncio
import datetime as dt
from zoneinfo import ZoneInfo
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.api.v1 import (
    account,
    actions,
    ask,
    auth,
    chat,
    day,
    feedback,
    lifeline,
    live,
    lock,
    notices,
    graph,
    health,
    insights,
    ingest,
    integrations,
    memory,
    people,
    questions,
    saved,
    experiences,
    profile,
    speech,
    sessions,
    storage,
    tasks,
    utterances,
    voice,
)
from app.config import Settings, get_settings
from app.container import Container, build_container
from app.core.errors import AudaxityError
from app.services import redaction_sweep
from app.core.logging import configure_logging, get_logger, log_event
from app.models.dto import ErrorResponse

logger = get_logger(__name__)


async def _briefing_loop(container) -> None:
    """Send each user their briefing once their local time arrives.

    Deliberately a simple in-process loop rather than a job scheduler: there
    is one process, the work is tiny, and a missed tick costs at most one
    briefing. `due_for_briefing` uses a five-minute window so a late tick
    still fires.
    """
    interval = container.settings.briefing_check_seconds
    sent_on: dict[str, str] = {}
    while True:
        try:
            await asyncio.sleep(interval)
            for user in await container.users_repo.list():
                if not await container.briefing_service.due_for_briefing(user):
                    continue
                today = str(
                    (await container.briefing_service.build(user)).local_date
                )
                # One briefing per local day, even if several ticks land
                # inside the window.
                if sent_on.get(user.id) == today:
                    continue
                sent_on[user.id] = today
                # Chasing first, so the briefing counts what it drafted.
                try:
                    nudges = await container.chasing_service.propose(user)
                    await container.briefing_service.notify_actions_ready(
                        user.id, len(nudges), nudges
                    )
                except Exception:  # noqa: BLE001 - the briefing still goes
                    logger.exception("chasing failed")
                await container.briefing_service.send_briefing(user)
        except asyncio.CancelledError:
            raise
        except Exception:  # pragma: no cover - the loop must outlive failures
            logger.exception("briefing scheduler tick failed")


async def _recovery_loop(container, every_s: float = 3600.0) -> None:
    """Hourly: re-run summaries that failed while a provider was down."""
    while True:
        try:
            await asyncio.sleep(every_s)
            await container.session_service.finish_left_open()
            await container.pipeline.rescue_stranded()
            await container.pipeline.retry_degraded()
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - the loop must survive
            log_event(logger, "pipeline.recovery_failed", error=str(exc)[:200])


async def _consolidation_loop(container) -> None:
    """Read the day's conversations for experiences, at night, per user.

    Night in the user's own zone: the pass costs an LLM call per new
    conversation, and doing it while they sleep keeps it off every path
    they wait on. Once per local date; a missed night is caught up by the
    next, because it reads everything not read before, not "yesterday".
    """
    settings = container.settings
    ran_on: dict[str, str] = {}
    while True:
        try:
            await asyncio.sleep(settings.consolidation_check_seconds)
            if not settings.consolidation_enabled:
                continue
            for user in await container.users_repo.list():
                try:
                    local = dt.datetime.now(ZoneInfo(user.tz or "UTC"))
                except Exception:  # noqa: BLE001 - a bad zone falls back
                    local = dt.datetime.now(dt.UTC)
                today = local.date().isoformat()
                if local.hour != settings.consolidation_hour or ran_on.get(user.id) == today:
                    continue
                ran_on[user.id] = today
                await container.experience_service.consolidate(user.id)
                # After consolidation, so tonight's experiences are in it.
                await container.profile_service.refresh(user.id)
        except asyncio.CancelledError:
            raise
        except Exception:  # pragma: no cover - the loop must outlive failures
            logger.exception("consolidation tick failed")


async def _warm_embeddings(container) -> None:
    """Load the embedding model in the background as the server comes up.

    Measured on this machine: the first semantic query after a restart took
    42 s (torch import, model load), every later one under 0.1 s. Paying that
    here, off the request path, means nobody's first question waits for it.
    A failure is reported by `/v1/health` and costs nothing else: retrieval
    falls back to keywords.
    """
    if container.vectors is None:
        return
    try:
        await container.vectors.embedder.embed_query("warm up")
        log_event(logger, "embeddings.warm")
    except Exception as exc:  # noqa: BLE001 - surfaced through readiness
        log_event(logger, "embeddings.warm_failed", error=str(exc))


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    container = app.state.container
    await container.pipeline.start()
    scheduler = asyncio.create_task(_briefing_loop(container))
    warmer = asyncio.create_task(_warm_embeddings(container))
    consolidator = asyncio.create_task(_consolidation_loop(container))
    recovery = asyncio.create_task(_recovery_loop(container))
    requeued = await container.pipeline.requeue_unfinished()
    await container.pipeline.rescue_stranded()
    await container.session_service.finish_left_open()

    # The standing retention instruction, applied here rather than by a
    # scheduler. A policy that only runs on a timer silently stops holding
    # the moment the timer breaks; one that runs every time the server
    # comes up cannot drift for longer than an uptime. Default is 0, which
    # keeps everything and does nothing at all.
    purged = await container.storage_service.apply_retention(
        retention_days=container.settings.audio_retention_days
    )

    # Secrets said aloud are removed at ingest; this applies the same rules
    # to what was stored before them, once per version of the rules. Awaited,
    # so nothing is served from a store the current rules have not seen.
    try:
        await redaction_sweep.sweep_if_rules_changed(container)
    except Exception as exc:  # noqa: BLE001 - must not stop the server
        log_event(logger, "redaction.sweep_failed", error=str(exc))

    log_event(
        logger,
        "app.started",
        app_env=container.settings.app_env,
        transcription_provider=container.settings.transcription_provider,
        requeued_jobs=requeued,
        audio_retention_days=container.settings.audio_retention_days,
        audio_purged_segments=purged.segments_affected,
    )
    try:
        yield
    finally:
        for task in (scheduler, warmer, consolidator, recovery):
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
        await container.pipeline.stop()
        if container.postgres is not None:
            await container.postgres.close()


def create_app(
    settings: Settings | None = None, *, container: Container | None = None
) -> FastAPI:
    """Build the app. Tests inject a container wired to a temp dir + fake driver."""
    settings = settings or get_settings()
    configure_logging(settings.log_level)

    app = FastAPI(
        title="Audaxity API",
        version="0.1.0",
        description=(
            "Conversation-aware assistant backend. Phase 0-2: ingest, "
            "storage and transcription."
        ),
        lifespan=lifespan,
    )
    app.state.container = container or build_container(settings)

    # The Expo app runs from a different origin in development.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"] if settings.app_env != "prod" else [],
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.exception_handler(AudaxityError)
    async def handle_domain_error(
        _request: Request, exc: AudaxityError
    ) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content=ErrorResponse(code=exc.code, message=exc.message).model_dump(),
        )

    app.include_router(health.router, prefix="/v1")
    app.include_router(sessions.router, prefix="/v1")
    app.include_router(ingest.router, prefix="/v1")
    app.include_router(memory.router, prefix="/v1")
    app.include_router(graph.router, prefix="/v1")
    app.include_router(tasks.router, prefix="/v1")
    app.include_router(actions.router, prefix="/v1")
    app.include_router(ask.router, prefix="/v1")
    app.include_router(chat.router, prefix="/v1")
    app.include_router(day.router, prefix="/v1")
    app.include_router(lifeline.router, prefix="/v1")
    app.include_router(live.router, prefix="/v1")
    app.include_router(feedback.router, prefix="/v1")
    app.include_router(notices.router, prefix="/v1")
    app.include_router(insights.router, prefix="/v1")
    app.include_router(saved.router, prefix="/v1")
    app.include_router(experiences.router, prefix="/v1")
    app.include_router(profile.router, prefix="/v1")
    app.include_router(speech.router, prefix="/v1")
    app.include_router(storage.router, prefix="/v1")
    app.include_router(auth.router, prefix="/v1")
    app.include_router(integrations.router, prefix="/v1")
    app.include_router(voice.router, prefix="/v1")
    app.include_router(people.router, prefix="/v1")
    app.include_router(utterances.router, prefix="/v1")
    app.include_router(questions.router, prefix="/v1")
    app.include_router(account.router, prefix="/v1")
    app.include_router(lock.router, prefix="/v1")
    return app


app = create_app()
