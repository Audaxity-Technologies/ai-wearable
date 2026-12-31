"""Who you are, as your conversations show it: rhythms and a cited profile.

Every profile line carries the lines it rests on. Removing one retires it:
it is kept so the nightly refresh never writes the same thing again.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field

from app.api.deps import AuthServiceDep, ContainerDep, CurrentUserId
from app.models.profile import ProfileLine, ProfileSection, Routine
from app.services.profile import ProfileReport
from app.services.standing import Standing, StandingService

router = APIRouter(prefix="/profile", tags=["profile"])


class ProfileView(BaseModel):
    lines: list[ProfileLine]
    routines: list[Routine]
    #: Whether worries and moods they mention are kept.
    feelings: bool = True


class Told(BaseModel):
    section: ProfileSection
    text: str = Field(min_length=3, max_length=240)


class Feelings(BaseModel):
    keep: bool


def _not_found() -> HTTPException:
    return HTTPException(status.HTTP_404_NOT_FOUND, detail="No such profile line.")


@router.get("", response_model=ProfileView, summary="Your profile and routines")
async def get_profile(
    user_id: CurrentUserId, container: ContainerDep, include_retired: bool = False
) -> ProfileView:
    service = container.profile_service
    return ProfileView(
        lines=await service.profile(user_id, include_retired=include_retired),
        routines=await service.routines(user_id),
        feelings=await service.keeps_feelings(user_id),
    )


@router.get("/standing", response_model=Standing, summary="Totals, a year of days, milestones")
async def standing(
    user_id: CurrentUserId,
    auth: AuthServiceDep,
    container: ContainerDep,
    tz: Annotated[str | None, Query()] = None,
) -> Standing:
    """Counts only: nothing said, and nobody's name but the user's own."""
    user = await auth.get_user(user_id)
    return await StandingService(
        sessions=container.sessions_repo,
        tasks=container.tasks_repo,
        actions=container.actions_repo,
        threads=container.chat_threads_repo,
        people=container.people_repo,
        activity=container.activity,
    ).of(user, tz=tz or user.tz)


@router.post("/refresh", response_model=ProfileReport, summary="Refresh it now")
async def refresh(user_id: CurrentUserId, container: ContainerDep) -> ProfileReport:
    """What the nightly pass does. Routines are re-counted; the model is
    called only if something new has been said since the last refresh."""
    return await container.profile_service.refresh(user_id)


@router.post("/lines", response_model=ProfileLine, status_code=status.HTTP_201_CREATED,
             summary="Tell it something about you")
async def tell(body: Told, user_id: CurrentUserId, container: ContainerDep) -> ProfileLine:
    """Kept word for word, and no model is asked."""
    return await container.profile_service.tell(user_id, body.section, body.text)


@router.put("/feelings", response_model=Feelings, summary="Keep what you say you feel, or not")
async def feelings(body: Feelings, user_id: CurrentUserId, container: ContainerDep) -> Feelings:
    """Turning it off deletes the worries and moods already kept."""
    await container.profile_service.keep_feelings(user_id, body.keep)
    return body


@router.post("/lines/{line_id}/confirm", response_model=ProfileLine)
async def confirm(line_id: str, user_id: CurrentUserId, container: ContainerDep) -> ProfileLine:
    row = await container.profile_service.confirm(line_id, user_id=user_id)
    if row is None:
        raise _not_found()
    return row


@router.post("/lines/{line_id}/remove", response_model=ProfileLine)
async def remove(line_id: str, user_id: CurrentUserId, container: ContainerDep) -> ProfileLine:
    row = await container.profile_service.remove(line_id, user_id=user_id)
    if row is None:
        raise _not_found()
    return row
