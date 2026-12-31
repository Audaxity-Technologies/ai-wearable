"""Task routes."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Query, status

from app.api.deps import (
    ApprovalServiceDep,
    AuthServiceDep,
    ContainerDep,
    CurrentUserId,
    ReviewServiceDep,
    TaskServiceDep,
)
from app.models.dto import (
    CreateTaskRequest,
    ReviewAnswerRequest,
    TaskList,
    TaskResponse,
    UpdateTaskRequest,
)
from app.models.people import AttributionQuality
from app.models.review import LoopReview, ReviewQueue
from app.models.tasks import TaskStatus
from app.services.loops import OpenLoopLedger

router = APIRouter(prefix="/tasks", tags=["tasks"])


@router.post(
    "",
    response_model=TaskResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Add a task by hand",
)
async def create_task(
    body: CreateTaskRequest, service: TaskServiceDep, user_id: CurrentUserId
) -> TaskResponse:
    task = await service.create_by_hand(
        user_id=user_id,
        title=body.title,
        tz=body.tz,
        due_date=body.due_date,
        due_time=body.due_time,
        duration_min=body.duration_min,
        task_id=str(body.id) if body.id else None,
    )
    side = (await service.sides(user_id, [task]))[task.id]
    return TaskResponse.from_domain(
        task, overdue=service.is_overdue(task), side=side
    )


@router.get("", response_model=TaskList, summary="List tasks")
async def list_tasks(
    service: TaskServiceDep,
    user_id: CurrentUserId,
    task_status: Annotated[TaskStatus | None, Query(alias="status")] = None,
    owner: Annotated[str | None, Query()] = None,
    project: Annotated[str | None, Query()] = None,
    overdue: Annotated[
        bool, Query(description="Only tasks past a confidently resolved date")
    ] = False,
    needs_clarification: Annotated[
        bool, Query(description="Only tasks whose deadline is ambiguous")
    ] = False,
) -> TaskList:
    tasks = await service.list_tasks(
        user_id=user_id,
        status=task_status,
        owner=owner,
        project=project,
        overdue_only=overdue,
        needs_clarification_only=needs_clarification,
    )
    sides = await service.sides(user_id, tasks)
    return TaskList(
        tasks=[
            TaskResponse.from_domain(
                task, overdue=service.is_overdue(task), side=sides[task.id]
            )
            for task in tasks
        ],
        total=len(tasks),
    )


@router.get(
    "/open-loops",
    response_model=OpenLoopLedger,
    summary="What you owe, and what you are owed",
)
async def open_loops(
    service: TaskServiceDep,
    auth: AuthServiceDep,
    user_id: CurrentUserId,
) -> OpenLoopLedger:
    """The cross-conversation view of outstanding commitments.

    The user's own names are resolved here rather than in the service, so
    that attribution depends on the account record and never on a string the
    client supplied.
    """
    self_names: list[str] = []
    tz = "UTC"
    try:
        user = await auth.get_user(user_id)
    except Exception:
        # Dev mode with `auth_required` off has no user record. The ledger
        # still works; everything simply lands in `unattributed`, which is
        # the honest outcome when we do not know who the user is.
        user = None
    if user is not None:
        tz = user.tz
        self_names = [name for name in (user.display_name,) if name]

    return await service.open_loops(
        user_id=user_id, self_names=self_names, tz=tz
    )


@router.get(
    "/attribution",
    response_model=AttributionQuality,
    summary="How well we are answering who said this",
)
async def attribution_quality(
    service: TaskServiceDep,
    user_id: CurrentUserId,
) -> AttributionQuality:
    """Counts of stored rows, and the population owner enrolment would address.

    Declared before `/{task_id}` so the path is not read as a task id.
    """
    return await service.attribution_quality(user_id)


async def _user_context(auth, user_id: str) -> tuple[str, list[str]]:
    """Timezone and the user's own names, from the account record only.

    Same reasoning as `open_loops` above: attribution must never depend on a
    string the client supplied.
    """
    try:
        user = await auth.get_user(user_id)
    except Exception:
        return "UTC", []
    return user.tz, [name for name in (user.display_name,) if name]


@router.get(
    "/review",
    response_model=ReviewQueue,
    summary="Today's loops worth asking about",
)
async def review_queue(
    service: ReviewServiceDep,
    auth: AuthServiceDep,
    user_id: CurrentUserId,
    mark_asked: bool = False,
) -> ReviewQueue:
    """At most three questions, chosen by score, with the refusals counted.

    `mark_asked` is opt-in rather than automatic: reading the queue must not
    burn the re-ask cooldown, because a client that prefetches or re-renders
    would then silence loops the user never saw. The client that actually
    shows the cards passes it.
    """
    tz, self_names = await _user_context(auth, user_id)
    queue = await service.queue(user_id=user_id, self_names=self_names, tz=tz)
    if mark_asked and queue.cards:
        await service.mark_asked(
            user_id=user_id, task_ids=[card.task_id for card in queue.cards]
        )
    return queue


@router.post(
    "/{task_id}/review",
    response_model=LoopReview,
    summary="Answer a loop review card",
)
async def answer_review(
    task_id: str,
    body: ReviewAnswerRequest,
    service: ReviewServiceDep,
    user_id: CurrentUserId,
) -> LoopReview:
    """`done` completes the task; `remind` snoozes it; `drop` is terminal."""
    return await service.answer(
        user_id=user_id, task_id=task_id, answer=body.answer
    )


@router.get("/{task_id}", response_model=TaskResponse)
async def get_task(
    task_id: str, service: TaskServiceDep, user_id: CurrentUserId
) -> TaskResponse:
    task = await service.get(task_id, user_id=user_id)
    side = (await service.sides(user_id, [task]))[task.id]
    return TaskResponse.from_domain(
        task, overdue=service.is_overdue(task), side=side
    )


@router.patch(
    "/{task_id}",
    response_model=TaskResponse,
    summary="Edit or complete a task (user correction)",
)
async def update_task(
    task_id: str,
    body: UpdateTaskRequest,
    service: TaskServiceDep,
    approvals: ApprovalServiceDep,
    container: ContainerDep,
    user_id: CurrentUserId,
) -> TaskResponse:
    """`status: cancelled` removes it, with anything waiting for approval
    about it. Kept rather than deleted, so reading the same conversation
    again does not bring it back."""
    task = await service.update(
        task_id,
        user_id=user_id,
        title=body.title,
        owner=body.owner,
        status=body.status,
        due_date=body.due_date,
        due_time=body.due_time,
        duration_min=body.duration_min,
        project=body.project,
        clear_due=body.clear_due,
        important=body.important,
    )
    if body.owner is not None:
        await container.correction_service.owner_settled(task)
    if body.status is TaskStatus.CANCELLED:
        await approvals.withdraw_for_task(task_id, user_id=user_id)
    side = (await service.sides(user_id, [task]))[task.id]
    return TaskResponse.from_domain(
        task, overdue=service.is_overdue(task), side=side
    )
