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
from app.models.feedback import Feedback, Preference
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
from app.repositories.blob import LocalBlobStore, PostgresBlobStore
from app.services.embeddings.factory import build_embedder
from app.services.embeddings.index import VectorIndex
from app.core.crypto import Cipher, build_cipher
from app.repositories.base import Repository
from app.services import usage
from app.services.activity import ActivityDay, ActivityLog, SurveyAnswer
from app.repositories.json_repo import JsonRepository
from app.repositories.postgres import PostgresRepository, PostgresStore
from app.services.embeddings.pg_index import PgVectorIndex
from app.services.actions import ActionEngine
from app.services.analysis import AnalysisService
from app.services.approval import ApprovalService
from app.services.auth import AuthService
from app.services.briefing import BriefingService
from app.services.ask import AskService
from app.services.attribution import only_one_spoke
from app.services.llm.base import LLMDriver
from app.services.live import LiveService
from app.services.llm.factory import build_llm_driver, build_reader_driver
from app.services.executors import build_executors, build_google_executors
from app.services.google import GoogleOAuthService
from app.services.feedback import FeedbackService
from app.services.follow_ups import FollowUpService
from app.services.graph import GraphService
from app.services.another_time import AnotherTimeService
from app.services.chasing import ChasingService
from app.services.notices import Notice, NoticeService
from app.services.memory import MemoryService
from app.services.rejections import RejectionService
from app.services.notifications import ExpoPushDriver, NullPushDriver
from app.services.query import QueryReader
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
from app.models.lock import LockState
from app.repositories.private import HidingRepository, PrivateIndex
from app.services.lock import LockService
from app.services.correction import CorrectionService
from app.services.speech.service import SpeechService


#: Collections that hold, or quote, what was said in a conversation.
#: `tests/test_lock.py` fails when a new collection is on neither list.
HIDEABLE = frozenset(
    {
        "sessions", "segments", "utterances", "analyses", "memories", "tasks",
        "actions", "notices", "chat_threads", "experiences", "profile",
        "routines", "saved", "people",
    }
)
NOT_HIDEABLE = frozenset(
    {
        "jobs", "rejections", "graph_edges", "loop_reviews", "users", "devices",
        "google_accounts", "voice_profiles", "profile_state",
        "consolidation", "feedback", "preferences", "usage_days",
        "activity_days", "survey_answers", "locks",
    }
)


@dataclass(slots=True)
class Container:
    settings: Settings
    cipher: Cipher
    sessions_repo: Repository[Session]
    segments_repo: Repository[Segment]
    jobs_repo: Repository[Job]
    analyses_repo: Repository[ConversationAnalysis]
    memories_repo: Repository[Memory]
    rejections_repo: Repository[Rejection]
    tasks_repo: Repository[Task]
    graph_edges_repo: Repository[GraphEdge]
    loop_reviews_repo: Repository[LoopReview]
    actions_repo: Repository[Action]
    users_repo: Repository[User]
    devices_repo: Repository[Device]
    google_accounts_repo: Repository[GoogleAccount]
    voice_profiles_repo: Repository[VoiceProfile]
    people_repo: Repository[Person]
    utterances_repo: Repository[Utterance]
    chat_threads_repo: Repository[ChatThread]
    saved_repo: Repository[SavedItem]
    experiences_repo: Repository[Experience]
    experience_service: ExperienceService
    profile_service: ProfileService
    blobs: LocalBlobStore | PostgresBlobStore
    driver: TranscriptionDriver
    llm: LLMDriver
    analysis_service: AnalysisService
    memory_service: MemoryService
    rejection_service: RejectionService
    task_service: TaskService
    graph_service: GraphService
    review_service: ReviewService
    action_engine: ActionEngine
    notice_service: NoticeService
    chasing_service: ChasingService
    another_time_service: AnotherTimeService
    feedback_service: FeedbackService
    approval_service: ApprovalService
    retrieval_service: RetrievalService
    ask_service: AskService
    live_service: LiveService
    speech_service: SpeechService
    auth_service: AuthService
    google_oauth: GoogleOAuthService
    voice_service: VoiceService
    person_service: PersonService
    utterance_service: UtteranceService
    correction_service: CorrectionService
    lock_service: LockService
    private_index: PrivateIndex
    #: `None` when `embedding_provider` is "none": keyword retrieval only.
    vectors: VectorIndex | PgVectorIndex | None
    #: Set when records or vectors are in Postgres; health reports it.
    postgres: PostgresStore | None
    #: Every repository by collection name: what a migration walks.
    collections: dict[str, Repository]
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
    activity: ActivityLog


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

    # Where records live. JSON files by default; Postgres once configured,
    # for everything at once - a half-migrated store would split one
    # person's history across two places.
    if (
        settings.storage_backend == "postgres" or settings.vector_backend == "pgvector"
    ) and not settings.database_url:
        raise ValueError(
            "STORAGE_BACKEND=postgres or VECTOR_BACKEND=pgvector needs DATABASE_URL"
        )
    postgres = (
        PostgresStore(settings.database_url)
        if settings.storage_backend == "postgres" or settings.vector_backend == "pgvector"
        else None
    )

    collections: dict[str, Repository] = {}

    def repo(name: str, model: type, cipher: Cipher | None | object = ...) -> Repository:
        sealed = repo_cipher if cipher is ... else cipher  # type: ignore[assignment]
        built: Repository
        if settings.storage_backend == "postgres":
            assert postgres is not None
            built = PostgresRepository(postgres, name, model, cipher=sealed)
        else:
            built = JsonRepository(settings.store_dir / f"{name}.json", model, cipher=sealed)
        # The registry holds the store itself: erasing and exporting an
        # account must reach what every screen leaves out.
        collections[name] = built
        if index is not None and name in HIDEABLE:
            return HidingRepository(built, name, index)
        return built

    repo_cipher = cipher
    index: PrivateIndex | None = None

    lock_service = LockService(
        locks=repo("locks", LockState), secret=settings.jwt_secret
    )
    private_index = PrivateIndex(
        sessions=repo("sessions", Session), lock_on=lock_service.enabled
    )
    index = private_index
    sessions_repo: Repository[Session] = HidingRepository(
        collections["sessions"], "sessions", private_index
    )
    segments_repo: Repository[Segment] = repo("segments", Segment)
    jobs_repo: Repository[Job] = repo("jobs", Job)
    analyses_repo: Repository[ConversationAnalysis] = repo("analyses", ConversationAnalysis)
    memories_repo: Repository[Memory] = repo("memories", Memory)
    rejections_repo: Repository[Rejection] = repo("rejections", Rejection)
    tasks_repo: Repository[Task] = repo("tasks", Task)
    actions_repo: Repository[Action] = repo("actions", Action)
    users_repo: Repository[User] = repo("users", User)
    devices_repo: Repository[Device] = repo("devices", Device)
    google_accounts_repo: Repository[GoogleAccount] = repo("google_accounts", GoogleAccount)
    voice_profiles_repo: Repository[VoiceProfile] = repo("voice_profiles", VoiceProfile)
    people_repo: Repository[Person] = repo("people", Person)
    saved_repo: Repository[SavedItem] = repo("saved", SavedItem, cipher=None)
    # Counts and model names only, never content: kept readable on purpose.
    usage.meter.attach(repo("usage_days", usage.UsageDay, cipher=None))
    experiences_repo: Repository[Experience] = repo("experiences", Experience)
    profile_repo: Repository[ProfileLine] = repo("profile", ProfileLine)
    routines_repo: Repository[Routine] = repo("routines", Routine)
    profile_state_repo: Repository[ProfileState] = repo("profile_state", ProfileState)
    consolidation_repo: Repository[ConsolidationState] = repo("consolidation", ConsolidationState)
    utterances_repo: Repository[Utterance] = repo("utterances", Utterance)
    blobs: LocalBlobStore | PostgresBlobStore
    if settings.blob_backend == "postgres":
        assert postgres is not None, "BLOB_BACKEND=postgres needs DATABASE_URL"
        blobs = PostgresBlobStore(postgres, cipher=cipher)
    else:
        blobs = LocalBlobStore(settings.audio_dir, cipher=cipher)
    # Its own root, not the audio store's: retention and storage reports walk
    # the audio directory, and a vector file is not a recording.
    embedder = build_embedder(settings)
    vectors: VectorIndex | PgVectorIndex | None = None
    if embedder is not None and settings.vector_backend == "pgvector":
        assert postgres is not None
        vectors = PgVectorIndex(embedder=embedder, store=postgres)
    elif embedder is not None:
        vectors = VectorIndex(
            embedder=embedder,
            store=LocalBlobStore(settings.data_dir / "vectors", cipher=cipher),
        )

    transcription_driver = driver or build_transcription_driver(settings)
    llm_driver = llm or build_llm_driver(settings)
    rejection_service = RejectionService(rejections=rejections_repo)
    analysis_service = AnalysisService(
        driver=llm_driver, rejections=rejection_service
    )
    graph_edges_repo: Repository[GraphEdge] = repo("graph_edges", GraphEdge)
    graph_service = GraphService(
        edges=graph_edges_repo, memories=memories_repo
    )
    memory_service = MemoryService(
        memories=memories_repo,
        rejections=rejection_service,
        graph=graph_service,
    )
    person_service = PersonService(people=people_repo, users=users_repo)
    utterance_service = UtteranceService(utterances=utterances_repo)
    # A test's own model is for answering; reading with it would eat the
    # response the test scripted.
    query_reader = QueryReader(
        llm=None if llm is not None else build_reader_driver(settings)
    )
    question_parser = QuestionParser(
        reader=query_reader,
        vectors=vectors,
        tasks=tasks_repo,
        people=person_service,
        utterances=utterance_service,
        sessions=sessions_repo,
    )
    chat_threads_repo: Repository[ChatThread] = repo("chat_threads", ChatThread)
    feedback_service = FeedbackService(
        feedback=repo("feedback", Feedback),
        preferences=repo("preferences", Preference),
    )
    chat_service = ChatService(
        feedback=feedback_service,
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
        people=person_service,
    )
    task_service = TaskService(tasks=tasks_repo, people=person_service)
    loop_reviews_repo: Repository[LoopReview] = repo("loop_reviews", LoopReview)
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
    action_engine = ActionEngine(actions=actions_repo, people=person_service)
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
        actions=actions_repo, executors=executors, tasks=task_service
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
    ask_service = AskService(
        retrieval=retrieval_service,
        driver=llm_driver,
        feedback=feedback_service,
        reader=query_reader,
    )
    experience_service = ExperienceService(
        experiences=experiences_repo,
        state=consolidation_repo,
        sessions=sessions_repo,
        analyses=analyses_repo,
        utterances=utterances_repo,
        llm=llm_driver,
        retrieval=retrieval_service,
    )
    async def nobody_else_spoke(session: Session) -> bool:
        return only_one_spoke(
            await analyses_repo.get(session.id), session,
            names=await person_service.self_names(session.user_id),
        )

    profile_service = ProfileService(
        lines=profile_repo,
        routines=routines_repo,
        state=profile_state_repo,
        sessions=sessions_repo,
        utterances=utterances_repo,
        experiences=experiences_repo,
        people=people_repo,
        memories=memories_repo,
        tasks=tasks_repo,
        threads=chat_threads_repo,
        names_of=person_service.self_names,
        alone=nobody_else_spoke,
        llm=llm_driver,
    )
    auth_service = AuthService(
        users=users_repo, devices=devices_repo, settings=settings
    )
    push_driver = (
        ExpoPushDriver() if settings.push_provider == "expo" else NullPushDriver()
    )
    live_service = LiveService(
        settings=settings,
        retrieval=retrieval_service,
        tasks=tasks_repo,
        actions=actions_repo,
        approvals=approval_service,
        task_service=task_service,
        voice=voice_service,
        lock=lock_service,
    )
    notice_service = NoticeService(
        notices=repo("notices", Notice), sessions=sessions_repo
    )
    another_time_service = AnotherTimeService(
        actions=actions_repo,
        tasks=tasks_repo,
        sessions=sessions_repo,
        analyses=analyses_repo,
        users=users_repo,
        people=person_service,
    )
    chasing_service = ChasingService(
        tasks=tasks_repo,
        actions=actions_repo,
        sessions=sessions_repo,
        people=person_service,
    )
    briefing_service = BriefingService(
        notices=notice_service,
        auth=auth_service,
        tasks=task_service,
        actions=approval_service,
        push=push_driver,
        lock=lock_service,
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
        follow_ups=FollowUpService(
            actions=actions_repo,
            users=users_repo,
            sessions=sessions_repo,
            people=person_service,
            driver=llm_driver,
            feedback=feedback_service,
        ),
        briefing=briefing_service,
        people=person_service,
        voice=voice_service,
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
        activity=ActivityLog(
            repo("activity_days", ActivityDay, cipher=None),
            repo("survey_answers", SurveyAnswer, cipher=None),
        ),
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
        notice_service=notice_service,
        chasing_service=chasing_service,
        another_time_service=another_time_service,
        live_service=live_service,
        feedback_service=feedback_service,
        approval_service=approval_service,
        retrieval_service=retrieval_service,
        ask_service=ask_service,
        speech_service=SpeechService(build_speech_driver(settings)),
        auth_service=auth_service,
        google_oauth=google_oauth,
        voice_service=voice_service,
        person_service=person_service,
        utterance_service=utterance_service,
        lock_service=lock_service,
        private_index=private_index,
        correction_service=CorrectionService(
            sessions=sessions_repo,
            segments=segments_repo,
            analyses=analyses_repo,
            utterances=utterances_repo,
            tasks=tasks_repo,
            actions=actions_repo,
            engine=action_engine,
            memory=memory_service,
            people=person_service,
        ),
        chat_threads_repo=chat_threads_repo,
        postgres=postgres,
        collections=collections,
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
