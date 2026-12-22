"""Utterance routes: memory phase C.

Deliberately a **filter**, not a search. Phase D builds the parser that
decides which filter a question implies; phase F adds embeddings as a ranker
inside a filtered set. Shipping the filter first is what keeps a wrong answer
visibly wrong rather than plausibly wrong.

`total` is returned alongside the page so a caller can tell "nothing matched"
from "a great deal matched" - which is the difference between answering
honestly and answering confidently.
"""

from __future__ import annotations

import datetime as dt
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel

from app.api.deps import (
    ContainerDep,
    CurrentUserId,
    PersonServiceDep,
    SessionServiceDep,
    UtteranceServiceDep,
    VoiceServiceDep,
)
from app.core.errors import NotFoundError, ValidationError
from app.models.analysis import SpeechAct
from app.models.utterances import Utterance, UtteranceList, UtteranceResponse
from app.services.people import PersonService
from app.services.voice.speakers import SELF, label_for

router = APIRouter(prefix="/utterances", tags=["utterances"])

MAX_LIMIT = 500


async def _named(
    rows: list[Utterance], people: PersonService, user_id: str
) -> list[UtteranceResponse]:
    """Responses with `speaker_name` filled in from the people index."""
    names: dict[str, str] = {}
    if any(row.speaker_person_id for row in rows):
        names = {p.id: p.canonical_name for p in await people.list_people(user_id)}
    out = []
    for row in rows:
        response = UtteranceResponse.from_domain(row)
        response.speaker_name = label_for(row.speaker_person_id, names.get)
        out.append(response)
    return out


@router.get(
    "",
    response_model=UtteranceList,
    summary="Filter utterances by time, place, act or text",
)
async def list_utterances(
    service: UtteranceServiceDep,
    user_id: CurrentUserId,
    people: PersonServiceDep,
    since: Annotated[dt.datetime | None, Query()] = None,
    until: Annotated[dt.datetime | None, Query()] = None,
    act: Annotated[SpeechAct | None, Query()] = None,
    actionable_only: Annotated[bool, Query()] = False,
    place: Annotated[str | None, Query()] = None,
    speaker_person_id: Annotated[str | None, Query()] = None,
    contains: Annotated[str | None, Query()] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 100,
) -> UtteranceList:
    """The shape phase D will drive.

    "What did we decide at the office last Tuesday" is
    `act=decision&place=office&since=...&until=...` - a filter over sentences,
    which is what the session-grained retrieval could never express.
    """
    rows, total = await service.query(
        user_id=user_id,
        since=since,
        until=until,
        act=act,
        actionable_only=actionable_only,
        place=place,
        speaker_person_id=speaker_person_id,
        contains=contains,
        limit=limit,
    )
    return UtteranceList(utterances=await _named(rows, people, user_id), total=total)


@router.get(
    "/by-session/{session_id}",
    response_model=UtteranceList,
    summary="One conversation's utterances, in order",
)
async def utterances_for_session(
    session_id: str,
    service: UtteranceServiceDep,
    sessions: SessionServiceDep,
    user_id: CurrentUserId,
    people: PersonServiceDep,
) -> UtteranceList:
    """Ownership is checked through the session, which 404s for someone
    else's id rather than confirming it exists."""
    await sessions.get_session(session_id, user_id=user_id)
    rows = await service.for_session(session_id)
    return UtteranceList(utterances=await _named(rows, people, user_id), total=len(rows))


class SpeakerRequest(BaseModel):
    #: The person who said it. Omit with `me` true for the user.
    person_id: str | None = None
    me: bool = False


class SpeakerResult(BaseModel):
    utterance: UtteranceResponse
    #: Whether the voice was learned too. False once the audio is gone
    #: (it is kept a few days) or the line is too short; the label stays.
    learned: bool
    detail: str = ""


@router.post(
    "/{utterance_id}/speaker",
    response_model=SpeakerResult,
    summary="Say who spoke this line; their voice is learned from it",
)
async def set_speaker(
    utterance_id: str,
    body: SpeakerRequest,
    user_id: CurrentUserId,
    container: ContainerDep,
    voice: VoiceServiceDep,
    people: PersonServiceDep,
) -> SpeakerResult:
    """The user is the authority on who said what.

    The label is kept on the line (and its span) whatever happens. The line's
    audio, while it is still held, also teaches that voice, so the next
    conversation recognises them without being told.
    """
    if body.me == bool(body.person_id):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT, "Give either person_id or me."
        )
    row = await container.utterances_repo.get(utterance_id)
    if row is None or row.user_id != user_id:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Line not found.")
    if body.person_id:
        try:
            await people.get(body.person_id, user_id=user_id)
        except NotFoundError as exc:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Person not found.") from exc
    speaker = SELF if body.me else str(body.person_id)

    learned, detail = False, ""
    segment = await container.segments_repo.get(row.segment_id)
    audio: bytes | None = None
    if segment is not None and segment.audio_deleted_at is None:
        try:
            audio = await container.blobs.get(segment.blob_key)
        except Exception:  # noqa: BLE001
            audio = None
    if audio is None:
        detail = "The recording is no longer kept, so the voice was not learned."
    else:
        try:
            await voice.learn(
                user_id,
                audio,
                row.offset_start_s,
                row.offset_end_s,
                person_id=None if body.me else body.person_id,
            )
            learned = True
        except ValidationError as exc:
            detail = str(exc)

    row.speaker_person_id = speaker
    row.touch()
    await container.utterances_repo.put(row)
    if segment is not None:
        for span in segment.spans:
            if (
                abs(span.start_s - row.offset_start_s) < 0.01
                and span.text.strip() == row.text
            ):
                span.speaker, span.speaker_score = speaker, None
        segment.touch()
        await container.segments_repo.put(segment)
    (named,) = await _named([row], people, user_id)
    return SpeakerResult(utterance=named, learned=learned, detail=detail)
