"""FastAPI dependencies."""

from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any, TypeVar

from fastapi import Depends, Request

from app.container import Container
from app.repositories.private import show_private
from app.services.lock import ConfirmError, LockedError
from app.services.approval import ApprovalService
from app.services.auth import AuthService
from app.services.briefing import BriefingService
from app.services.ask import AskService
from app.services.graph import GraphService
from app.services.memory import MemoryService
from app.services.rejections import RejectionService
from app.services.pipeline import PipelineService
from app.services.sessions import SessionService
from app.services.people import PersonService
from app.services.chat import ChatService
from app.services.day import DayService
from app.services.insights import InsightService
from app.services.saved import SavedService
from app.services.storage import StorageService
from app.services.questions import QuestionParser
from app.services.review import ReviewService
from app.services.tasks import TaskService
from app.services.utterances import UtteranceService
from app.services.voice.enrolment import VoiceService


def get_container(request: Request) -> Container:
    return request.app.state.container  # type: ignore[no-any-return]


def get_session_service(
    container: Annotated[Container, Depends(get_container)],
) -> SessionService:
    return container.session_service


def get_pipeline(
    container: Annotated[Container, Depends(get_container)],
) -> PipelineService:
    return container.pipeline


def get_memory_service(
    container: Annotated[Container, Depends(get_container)],
) -> MemoryService:
    return container.memory_service


def get_task_service(
    container: Annotated[Container, Depends(get_container)],
) -> TaskService:
    return container.task_service


def get_review_service(
    container: Annotated[Container, Depends(get_container)],
) -> ReviewService:
    return container.review_service


def get_graph_service(
    container: Annotated[Container, Depends(get_container)],
) -> GraphService:
    return container.graph_service


def get_approval_service(
    container: Annotated[Container, Depends(get_container)],
) -> ApprovalService:
    return container.approval_service


def get_ask_service(
    container: Annotated[Container, Depends(get_container)],
) -> AskService:
    return container.ask_service


def get_rejection_service(
    container: Annotated[Container, Depends(get_container)],
) -> RejectionService:
    return container.rejection_service


ContainerDep = Annotated[Container, Depends(get_container)]
AskServiceDep = Annotated[AskService, Depends(get_ask_service)]
TaskServiceDep = Annotated[TaskService, Depends(get_task_service)]
ReviewServiceDep = Annotated[ReviewService, Depends(get_review_service)]
GraphServiceDep = Annotated[GraphService, Depends(get_graph_service)]
ApprovalServiceDep = Annotated[ApprovalService, Depends(get_approval_service)]
MemoryServiceDep = Annotated[MemoryService, Depends(get_memory_service)]
RejectionServiceDep = Annotated[
    RejectionService, Depends(get_rejection_service)
]
SessionServiceDep = Annotated[SessionService, Depends(get_session_service)]
PipelineDep = Annotated[PipelineService, Depends(get_pipeline)]


def get_voice_service(
    container: Annotated[Container, Depends(get_container)],
) -> VoiceService:
    return container.voice_service


def get_person_service(
    container: Annotated[Container, Depends(get_container)],
) -> PersonService:
    return container.person_service


def get_utterance_service(
    container: Annotated[Container, Depends(get_container)],
) -> UtteranceService:
    return container.utterance_service


def get_question_parser(
    container: Annotated[Container, Depends(get_container)],
) -> QuestionParser:
    return container.question_parser


def get_chat_service(
    container: Annotated[Container, Depends(get_container)],
) -> ChatService:
    return container.chat_service


def get_day_service(
    container: Annotated[Container, Depends(get_container)],
) -> DayService:
    return container.day_service


def get_insight_service(
    container: Annotated[Container, Depends(get_container)],
) -> InsightService:
    return container.insight_service


def get_saved_service(
    container: Annotated[Container, Depends(get_container)],
) -> SavedService:
    return container.saved_service


def get_storage_service(
    container: Annotated[Container, Depends(get_container)],
) -> StorageService:
    return container.storage_service


def get_auth_service(
    container: Annotated[Container, Depends(get_container)],
) -> AuthService:
    return container.auth_service


def get_briefing_service(
    container: Annotated[Container, Depends(get_container)],
) -> BriefingService:
    return container.briefing_service


_E = TypeVar("_E", bound=Callable[..., Any])


def open_while_locked(endpoint: _E) -> _E:
    """Marks a handler that works while the lock is closed.

    Everything unmarked answers 423, so a new route is private until somebody
    decides otherwise; `tests/test_lock.py` holds the list of the marked ones.

    Recording has to be on it. A lock that stops the recorder loses the very
    conversation it was protecting, and those routes can only put things in.
    """
    endpoint.open_while_locked = True  # type: ignore[attr-defined]
    return endpoint


async def _pass_the_lock(request: Request, container: Container, user_id: str) -> None:
    """Refuse a locked request, and note what an open one may see."""
    lock = container.lock_service
    request.state.unlock = None
    request.state.locked = False
    show_private(False)
    if not await lock.enabled(user_id):
        return
    unlock = await lock.check(user_id, request.headers.get("x-unlock"))
    request.state.unlock = unlock
    if unlock is None:
        request.state.locked = True
        if not getattr(request.scope.get("endpoint"), "open_while_locked", False):
            raise LockedError("Audaxity is locked.")
    elif request.headers.get("x-show-private") == "1":
        if not unlock.reading:
            raise ConfirmError("Confirm it is you.")
        show_private(True)


async def resolve_user_id(
    request: Request,
    container: Annotated[Container, Depends(get_container)],
) -> str:
    """The user this request acts for.

    A bearer token always wins. When `auth_required` is off - tests, and local
    development before you have made an account - a `user_id` query parameter
    is accepted instead. That fallback is never available in production,
    because `auth_required` defaults to true and prod refuses to start with
    the development signing secret.
    """
    header = request.headers.get("authorization", "")
    if header.lower().startswith("bearer "):
        token = header[7:].strip()
        user = await container.auth_service.user_from_token(token)
        await container.activity.touch(user.id, request.url.path)
        await _pass_the_lock(request, container, user.id)
        return user.id

    if container.settings.auth_required:
        from app.core.security import AuthError

        raise AuthError("Sign in to continue.")

    user_id = request.query_params.get("user_id") or "dev-user"
    await _pass_the_lock(request, container, user_id)
    return user_id


async def require_fresh_unlock(
    request: Request, user_id: Annotated[str, Depends(resolve_user_id)]
) -> None:
    """For the few things worth proving it is you again: taking a copy of
    everything, changing the lock, changing whose voice is yours."""
    container = get_container(request)
    unlock = request.state.unlock
    if await container.lock_service.enabled(user_id) and not (unlock and unlock.fresh):
        raise ConfirmError("Confirm it is you.")


VoiceServiceDep = Annotated[VoiceService, Depends(get_voice_service)]
PersonServiceDep = Annotated[PersonService, Depends(get_person_service)]
UtteranceServiceDep = Annotated[
    UtteranceService, Depends(get_utterance_service)
]
QuestionParserDep = Annotated[QuestionParser, Depends(get_question_parser)]
ChatServiceDep = Annotated[ChatService, Depends(get_chat_service)]
DayServiceDep = Annotated[DayService, Depends(get_day_service)]
InsightServiceDep = Annotated[
    InsightService, Depends(get_insight_service)
]
SavedServiceDep = Annotated[SavedService, Depends(get_saved_service)]
StorageServiceDep = Annotated[
    StorageService, Depends(get_storage_service)
]
AuthServiceDep = Annotated[AuthService, Depends(get_auth_service)]
BriefingServiceDep = Annotated[BriefingService, Depends(get_briefing_service)]
CurrentUserId = Annotated[str, Depends(resolve_user_id)]
FreshUnlock = Annotated[None, Depends(require_fresh_unlock)]
