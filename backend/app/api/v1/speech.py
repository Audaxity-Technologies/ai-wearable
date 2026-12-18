"""The assistant's answers, read aloud.

POST a part of an answer (at most 200 characters; `AskResult.speech_parts`
is the answer already cut to size), get an id, then stream the audio from
`GET /v1/speech/{id}`. Two steps so the text travels in a body, never a URL,
and the player can stream with its own auth header. Audio is held in memory
for ten minutes and never stored.
"""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Response, status
from pydantic import BaseModel, Field

from app.api.deps import ContainerDep, CurrentUserId
from app.core.errors import SpeechError
from app.services.speech.base import PART_CHARS

router = APIRouter(prefix="/speech", tags=["speech"])


class SpeakRequest(BaseModel):
    text: str = Field(min_length=1, max_length=PART_CHARS)


class SpeakResponse(BaseModel):
    id: str
    provider: str
    model: str
    voice: str
    bytes: int


@router.post("", response_model=SpeakResponse, summary="Speak one part of an answer")
async def speak(
    body: SpeakRequest, user_id: CurrentUserId, container: ContainerDep
) -> SpeakResponse:
    try:
        speech_id, result = await container.speech_service.speak(body.text, user_id=user_id)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)) from exc
    except SpeechError as exc:
        # The app falls back to showing the text; say why, briefly.
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="The voice is unavailable just now.",
        ) from exc
    return SpeakResponse(
        id=speech_id, provider=result.provider, model=result.model,
        voice=result.voice, bytes=len(result.audio),
    )


@router.get(
    "/{speech_id}",
    response_class=Response,
    responses={200: {"content": {"audio/wav": {}}}},
    summary="The audio for a spoken part",
)
async def audio(speech_id: str, user_id: CurrentUserId, container: ContainerDep) -> Response:
    result = container.speech_service.audio(speech_id, user_id=user_id)
    if result is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, detail="Gone; speak it again.")
    return Response(
        content=result.audio, media_type=result.mime_type,
        headers={"Cache-Control": "private, max-age=600"},
    )
