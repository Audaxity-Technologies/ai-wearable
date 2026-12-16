"""Composition root.

Everything is wired once here and hung off `app.state`, so routes receive
services rather than constructing them. Tests build a container pointed at a
temp directory with the fake drivers.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.config import Settings
from app.models.analysis import ConversationAnalysis
from app.models.chat import ChatThread
from app.models.domain import Job, Segment, Session
from app.models.actions import Action
from app.models.integrations import GoogleAccount
from app.models.graph import GraphEdge
from app.models.memory import Memory, Rejection
from app.models.review import LoopReview
from app.models.tasks import Task
from app.models.users import Device, User
from app.models.people import Person
from app.models.saved import SavedItem
from app.models.experiences import ConsolidationState, Experience
from app.services.experiences import ExperienceService
from app.models.profile import ProfileLine, ProfileState, Routine
from app.services.profile import ProfileService
from app.models.utterances import Utterance
from app.models.voice import VoiceProfile
from app.repositories.blob import LocalBlobStore
from app.services.embeddings.factory import build_embedder
from app.services.embeddings.index import VectorIndex
from app.core.crypto import Cipher, build_cipher
from app.repositories.json_repo import JsonRepository
from app.services.actions import ActionEngine
from app.services.analysis import AnalysisService
from app.services.approval import ApprovalService
from app.services.auth import AuthService
from app.services.briefing import BriefingService
from app.services.ask import AskService
from app.services.llm.base import LLMDriver
from app.services.llm.factory import build_llm_driver
from app.services.executors import build_executors, build_google_executors
from app.services.google import GoogleOAuthService
from app.services.graph import GraphService
from app.services.memory import MemoryService
from app.services.rejections import RejectionService
from app.services.notifications import ExpoPushDriver, NullPushDriver
from app.services.retrieval import RetrievalService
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
from app.services.voice.factory import build_speaker_embedding_driver
from app.services.transcription.base import TranscriptionDriver
from app.services.transcription.factory import build_transcription_driver
from app.services.speech.factory import build_speech_driver
from app.services.speech.service import SpeechService


@dataclass(slots=True)
class Container:
    settings: Settings
    cipher: Cipher
    sessions_repo: JsonRepository[Session]
    segments_repo: JsonRepository[Segment]
    jobs_repo: JsonRepository[Job]
    analyses_repo: JsonRepository[ConversationAnalysis]
    memories_repo: JsonRepository[Memory]
    rejections_repo: JsonRepository[Rejection]
    tasks_repo: JsonRepository[Task]
    graph_edges_repo: JsonRepository[GraphEdge]
    loop_reviews_repo: JsonRepository[LoopReview]
    actions_repo: JsonRepository[Action]
    users_repo: JsonRepository[User]
    devices_repo: JsonRepository[Device]
    google_accounts_repo: JsonRepository[GoogleAccount]
    voice_profiles_repo: JsonRepository[VoiceProfile]
    people_repo: JsonRepository[Person]
    utterances_repo: JsonRepository[Utterance]
    chat_threads_repo: JsonRepository[ChatThread]
    saved_repo: JsonRepository[SavedItem]
    experiences_repo: JsonRepository[Experience]
    experience_service: ExperienceService
    profile_service: ProfileService
    blobs: LocalBlobStore
    driver: TranscriptionDriver
    llm: LLMDriver
    analysis_service: AnalysisService
    memory_service: MemoryService
    rejection_service: RejectionService
    task_service: TaskService
    graph_service: GraphService
    review_service: ReviewService
    action_engine: ActionEngine
    approval_service: ApprovalService
    retrieval_service: RetrievalService
    ask_service: AskService
    speech_service: SpeechService
    auth_service: AuthService
    google_oauth: GoogleOAuthService
    voice_service: VoiceService
    person_service: PersonService
    utterance_service: UtteranceService
    #: `None` when `embedding_provider` is "none": keyword retrieval only.
    vectors: VectorIndex | None
    question_parser: QuestionParser
    chat_service: ChatService
    day_service: DayService
    insight_service: InsightService
    saved_service: SavedService
    storage_service: StorageService
    briefing_service: BriefingService
    push: ExpoPushDriver | NullPushDriver
    pipeline: PipelineService
    session_service: SessionService


def build_container(
    settings: Settings,
    *,
    driver: TranscriptionDriver | None = None,
    llm: LLMDriver | None = None,
) -> Container:
    settings.store_dir.mkdir(parents=True, exist_ok=True)

    # One cipher for everything that touches disk. Built before any
    # store, so there is no window in which a repository exists without
    # it and quietly writes plaintext.
    cipher = build_cipher(
        settings.encryption_key, required=settings.require_encryption
    )

    sessions_repo: JsonRepository[Session] = JsonRepository(
        settings.store_dir / "sessions.json", Session,
        cipher=cipher
    )
    segments_repo: JsonRepository[Segment] = JsonRepository(
        settings.store_dir / "segments.json", Segment,
        cipher=cipher
    )
    jobs_repo: JsonRepository[Job] = JsonRepository(
        settings.store_dir / "jobs.json", Job,
        cipher=cipher
    )
    analyses_repo: JsonRepository[ConversationAnalysis] = JsonRepository(
        settings.store_dir / "analyses.json", ConversationAnalysis,
        cipher=cipher
    )
    memories_repo: JsonRepository[Memory] = JsonRepository(
        settings.store_dir / "memories.json", Memory,
        cipher=cipher
    )
    rejections_repo: JsonRepository[Rejection] = JsonRepository(
        settings.store_dir / "rejections.json", Rejection,
        cipher=cipher
    )
    tasks_repo: JsonRepository[Task] = JsonRepository(
        settings.store_dir / "tasks.json", Task,
        cipher=cipher
    )
    actions_repo: JsonRepository[Action] = JsonRepository(
        settings.store_dir / "actions.json", Action,
        cipher=cipher
    )
    users_repo: JsonRepository[User] = JsonRepository(
        settings.store_dir / "users.json", User,
        cipher=cipher
    )
    devices_repo: JsonRepository[Device] = JsonRepository(
        settings.store_dir / "devices.json", Device,
        cipher=cipher
    )
    google_accounts_repo: JsonRepository[GoogleAccount] = JsonRepository(
        settings.store_dir / "google_accounts.json", GoogleAccount,
        cipher=cipher
    )
    voice_profiles_repo: JsonRepository[VoiceProfile] = JsonRepository(
        settings.store_dir / "voice_profiles.json", VoiceProfile,
        cipher=cipher
    )
    people_repo: JsonRepository[Person] = JsonRepository(
        settings.store_dir / "people.json", Person,
        cipher=cipher
    )
    saved_repo: JsonRepository[SavedItem] = JsonRepository(
        settings.data_dir / "store" / "saved.json", SavedItem
    )
    experiences_repo: JsonRepository[Experience] = JsonRepository(
        settings.store_dir / "experiences.json", Experience, cipher=cipher
    )
    profile_repo: JsonRepository[ProfileLine] = JsonRepository(
        settings.store_dir / "profile.json", ProfileLine, cipher=cipher
    )
    routines_repo: JsonRepository[Routine] = JsonRepository(
        settings.store_dir / "routines.json", Routine, cipher=cipher
    )
    profile_state_repo: JsonRepository[ProfileState] = JsonRepository(
        settings.store_dir / "profile_state.json", ProfileState, cipher=cipher
    )
    consolidation_repo: JsonRepository[ConsolidationState] = JsonRepository(
        settings.store_dir / "consolidation.json", ConsolidationState, cipher=cipher
    )
    utterances_repo: JsonRepository[Utterance] = JsonRepository(
        settings.store_dir / "utterances.json", Utterance,
        cipher=cipher
    )
    blobs = LocalBlobStore(settings.audio_dir, cipher=cipher)
    # Its own root, not the audio store's: retention and storage reports walk
    # the audio directory, and a vector file is not a recording.
    embedder = build_embedder(settings)
    vectors = (
        VectorIndex(
            embedder=embedder,
            store=LocalBlobStore(settings.data_dir / "vectors", cipher=cipher),
        )
        if embedder is not None
        else None
    )

    transcription_driver = driver or build_transcription_driver(settings)
    llm_driver = llm or build_llm_driver(settings)
    rejection_service = RejectionService(rejections=rejections_repo)
    analysis_service = AnalysisService(
        driver=llm_driver, rejections=rejection_service
    )
    graph_edges_repo: JsonRepository[GraphEdge] = JsonRepository(
        settings.store_dir / "graph_edges.json", GraphEdge, cipher=cipher
    )
    graph_service = GraphService(
        edges=graph_edges_repo, memories=memories_repo
    )
    memory_service = MemoryService(
        memories=memories_repo,
        rejections=rejection_service,
        graph=graph_service,
    )
    person_service = PersonService(people=people_repo)
    utterance_service = UtteranceService(utterances=utterances_repo)
    question_parser = QuestionParser(
        people=person_service,
        utterances=utterance_service,
        sessions=sessions_repo,
    )
    chat_threads_repo: JsonRepository[ChatThread] = JsonRepository(
        settings.store_dir / "chat_threads.json", ChatThread,
        cipher=cipher
    )
    chat_service = ChatService(
        questions=question_parser,
        threads=chat_threads_repo,
        llm=llm_driver,
    )
    day_service = DayService(
        sessions=sessions_repo,
        segments=segments_repo,
        utterances=utterances_repo,
        tasks=tasks_repo,
        analyses=analyses_repo,
    )
    task_service = TaskService(tasks=tasks_repo, people=person_service)
    loop_reviews_repo: JsonRepository[LoopReview] = JsonRepository(
        settings.store_dir / "loop_reviews.json", LoopReview,
        cipher=cipher
    )
    review_service = ReviewService(reviews=loop_reviews_repo, tasks=task_service)
    saved_service = SavedService(items=saved_repo)
    storage_service = StorageService(
        segments=segments_repo, sessions=sessions_repo, blobs=blobs
    )
    insight_service = InsightService(
        tasks=task_service,
        people=people_repo,
        utterances=utterances_repo,
        task_records=tasks_repo,
    )
    action_engine = ActionEngine(actions=actions_repo)
    voice_service = VoiceService(
        profiles=voice_profiles_repo,
        driver=build_speaker_embedding_driver(settings),
    )
    google_oauth = GoogleOAuthService(
        accounts=google_accounts_repo,
        client_id=settings.google_client_id,
        client_secret=settings.google_client_secret,
        redirect_uri=settings.google_redirect_uri,
        jwt_secret=settings.jwt_secret,
        timeout_s=settings.google_timeout_s,
        enable_gmail=settings.google_enable_gmail,
    )
    # With no OAuth credentials the registry stays exactly as it was in
    # phase 5, so a deployment that never configures Google is unaffected by
    # phase 10 existing.
    executors = (
        build_google_executors(
            tasks=tasks_repo, oauth=google_oauth, llm=llm_driver,
            calendar_id=settings.google_calendar_id,
            timeout_s=settings.google_timeout_s,
        )
        if google_oauth.configured
        else build_executors(tasks=tasks_repo)
    )
    approval_service = ApprovalService(
        actions=actions_repo, executors=executors
    )

    retrieval_service = RetrievalService(
        sessions=sessions_repo,
        analyses=analyses_repo,
        memories=memories_repo,
        tasks=tasks_repo,
        utterances=utterances_repo,
        vectors=vectors,
        experiences=experiences_repo,
        routines=routines_repo,
        profile=profile_repo,
    )
    ask_service = AskService(retrieval=retrieval_service, driver=llm_driver)
    experience_service = ExperienceService(
        experiences=experiences_repo,
        state=consolidation_repo,
        sessions=sessions_repo,
        analyses=analyses_repo,
        utterances=utterances_repo,
        llm=llm_driver,
        retrieval=retrieval_service,
    )
    profile_service = ProfileService(
        lines=profile_repo,
        routines=routines_repo,
        state=profile_state_repo,
        sessions=sessions_repo,
        utterances=utterances_repo,
        experiences=experiences_repo,
        people=people_repo,
        llm=llm_driver,
    )
    auth_service = AuthService(
        users=users_repo, devices=devices_repo, settings=settings
    )
    push_driver = (
        ExpoPushDriver() if settings.push_provider == "expo" else NullPushDriver()
    )
    briefing_service = BriefingService(
        auth=auth_service,
        tasks=task_service,
        actions=approval_service,
        push=push_driver,
        insights=insight_service,
    )

    pipeline = PipelineService(
        sessions=sessions_repo,
        segments=segments_repo,
        jobs=jobs_repo,
        analyses=analyses_repo,
        blobs=blobs,
        driver=transcription_driver,
        analysis=analysis_service,
        memory=memory_service,
        tasks=task_service,
        utterances=utterance_service,
        vectors=vectors,
        actions=action_engine,
        briefing=briefing_service,
        worker_count=settings.pipeline_workers,
        max_attempts=settings.job_max_attempts,
        retry_backoff_s=settings.job_retry_backoff_s,
    )
    session_service = SessionService(
        sessions=sessions_repo,
        segments=segments_repo,
        jobs=jobs_repo,
        analyses=analyses_repo,
        memory=memory_service,
        tasks=task_service,
        approval=approval_service,
        utterances=utterance_service,
        vectors=vectors,
        experiences=experience_service,
        profile=profile_service,
        people=person_service,
        reviews=review_service,
        blobs=blobs,
        pipeline=pipeline,
        settings=settings,
    )
    return Container(
        settings=settings,
        sessions_repo=sessions_repo,
        segments_repo=segments_repo,
        jobs_repo=jobs_repo,
        analyses_repo=analyses_repo,
        memories_repo=memories_repo,
        rejections_repo=rejections_repo,
        tasks_repo=tasks_repo,
        graph_edges_repo=graph_edges_repo,
        loop_reviews_repo=loop_reviews_repo,
        actions_repo=actions_repo,
        users_repo=users_repo,
        devices_repo=devices_repo,
        google_accounts_repo=google_accounts_repo,
        voice_profiles_repo=voice_profiles_repo,
        people_repo=people_repo,
        utterances_repo=utterances_repo,
        saved_repo=saved_repo,
        experiences_repo=experiences_repo,
        experience_service=experience_service,
        profile_service=profile_service,
        blobs=blobs,
        cipher=cipher,
        driver=transcription_driver,
        llm=llm_driver,
        analysis_service=analysis_service,
        memory_service=memory_service,
        rejection_service=rejection_service,
        task_service=task_service,
        graph_service=graph_service,
        review_service=review_service,
        action_engine=action_engine,
        approval_service=approval_service,
        retrieval_service=retrieval_service,
        ask_service=ask_service,
        speech_service=SpeechService(build_speech_driver(settings)),
        auth_service=auth_service,
        google_oauth=google_oauth,
        voice_service=voice_service,
        person_service=person_service,
        utterance_service=utterance_service,
        chat_threads_repo=chat_threads_repo,
        vectors=vectors,
        question_parser=question_parser,
        chat_service=chat_service,
        day_service=day_service,
        insight_service=insight_service,
        saved_service=saved_service,
        storage_service=storage_service,
        briefing_service=briefing_service,
        push=push_driver,
        pipeline=pipeline,
        session_service=session_service,
    )
