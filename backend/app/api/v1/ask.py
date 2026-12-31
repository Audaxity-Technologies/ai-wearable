"""Ask: grounded question answering over the user's own history."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, File, Form, HTTPException, UploadFile, status

from app.api.deps import AskServiceDep, ContainerDep, CurrentUserId
from app.core.errors import TranscriptionError
from app.models.ask import AskMode, AskResult, VoiceAskResult
from app.models.dto import AskRequest
from app.services.speech.base import speech_parts

router = APIRouter(tags=["ask"])

#: A spoken question, not a conversation: a couple of minutes at most.
MAX_QUESTION_BYTES = 10 * 1024 * 1024


@router.post(
    "/ask",
    response_model=AskResult,
    summary="Ask a question about your conversations, memories and tasks",
)
async def ask(
    body: AskRequest, service: AskServiceDep, user_id: CurrentUserId
) -> AskResult:
    """Answers only from retrieved material.

    When nothing relevant is found the response says so, with
    `grounded: false` — no model call is made at all.
    """
    result = await service.ask(
        body.question,
        user_id=user_id,
        tz=body.tz,
        limit=body.limit,
        mode=body.mode,
        sees_plan="plan" in body.can,
    )
    result.speech_parts = speech_parts(result.answer)
    return result


@router.post(
    "/ask/voice",
    response_model=VoiceAskResult,
    summary="Ask by voice: the question is transcribed, then answered",
)
async def ask_by_voice(
    file: Annotated[UploadFile, File(description="The spoken question")],
    service: AskServiceDep,
    container: ContainerDep,
    user_id: CurrentUserId,
    tz: Annotated[str, Form()] = "UTC",
    mode: Annotated[AskMode, Form()] = AskMode.AUTO,
    can: Annotated[str, Form(description="Comma separated, as `can` in /ask")] = "",
) -> VoiceAskResult:
    """The question's audio is transcribed and discarded: it is a question
    to the assistant, not a conversation, so it is never stored or
    remembered."""
    audio = await file.read(MAX_QUESTION_BYTES + 1)
    if not audio:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail="No audio.")
    if len(audio) > MAX_QUESTION_BYTES:
        raise HTTPException(
            status.HTTP_413_CONTENT_TOO_LARGE, detail="Ask in under two minutes."
        )
    try:
        heard = await container.driver.transcribe(audio, filename=file.filename or "question.m4a")
    except TranscriptionError as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Couldn't hear the question just now; try typing it.",
        ) from exc
    question = " ".join(heard.text.split())
    if not question:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Didn't catch a question."
        )
    result = await service.ask(
        question, user_id=user_id, tz=tz, mode=mode, sees_plan="plan" in can.split(",")
    )
    result.speech_parts = speech_parts(result.answer)
    return VoiceAskResult(
        transcript=question, language=heard.language,
        transcribed_by=heard.provider, result=result,
    )
