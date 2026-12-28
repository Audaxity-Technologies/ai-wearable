"""Pipeline orchestrator.

Phase 3 runs three stages: transcribe each segment, finalize the session
(concatenate segment transcripts in `seq` order), then analyze the transcript
into structured items. Memory (phase 4) and actions (phase 5) hook in after
analysis.

Analysis is its own job rather than part of finalization, so an LLM outage
retries independently and never costs us the transcript.

Design notes:
- The in-memory `asyncio.Queue` is only a scheduler. Every unit of work also
  has a persisted `Job` record, which is what makes the pipeline resumable:
  `requeue_unfinished` on startup picks up anything left RUNNING or PENDING by
  a crash.
- Finalization is event-driven. A segment finishing checks whether its session
  is closed and fully transcribed, so there is no polling loop.
- Session status is only ever changed through `assert_transition`, so an
  illegal move raises instead of corrupting state.
"""

from __future__ import annotations

import asyncio
import datetime as dt
from collections import Counter, defaultdict

from app.core.errors import LLMError, TranscriptionError
from app.core.logging import get_logger, log_event
from app.core.time_utils import utc_now
from app.models.actions import Action
from app.models.analysis import ConversationAnalysis
from app.models.domain import Job, Segment, Session
from app.models.utterances import Utterance
from app.models.status import (
    JobStatus,
    JobType,
    SegmentStatus,
    SessionStatus,
    assert_transition,
)
from app.repositories.base import BlobStore, Repository
from app.services.actions import ActionEngine
from app.services.analysis import AnalysisService
from app.services.follow_ups import FollowUpService
from app.services.hindi import searchable
from app.services.memory import MemoryService
from app.services.people import PersonService
from app.services.tasks import TaskService
from app.services.utterances import UtteranceService
from app.services.embeddings.index import VectorIndex, vector_key
from app.services import redaction
from app.services.transcription import confidence, gate, hallucination
from app.services.transcription.base import TranscriptionDriver
from app.services.transcription.vocabulary import segment_vocabulary
from app.services.voice.enrolment import VoiceService
from app.services.voice.speakers import has_speakers, transcript_lines, voice_number
from app.repositories.private import showing_private
from app.services.attribution import attribute

logger = get_logger(__name__)

#: How much longer than other jobs a rate-limited draft waits to try again:
#: with the default backoff, one minute and then two.
DRAFT_PATIENCE = 30

#: Analysis waits much longer between tries than other jobs, and gets more of
#: them. Its failures are an overloaded or slow model ("503 high demand",
#: timeouts), which clear in minutes, not seconds. With the default backoff
#: the waits are 30 s, 1, 2, 4 and 8 minutes. Three tries 2 and 4 seconds
#: apart gave up on a 2 h 40 min recording, leaving it with no summary.
ANALYSIS_PATIENCE = 15
ANALYSIS_ATTEMPTS = 6

#: Segment states that need no further transcription work.
#: SKIPPED is finished too: the gate decided there was nothing to send. Left
#: out, a recording made only of skipped audio (two words, then stop) waits
#: forever on a transcription that will never come.
_TERMINAL_SEGMENT = frozenset(
    {SegmentStatus.TRANSCRIBED, SegmentStatus.FAILED, SegmentStatus.SKIPPED}
)


#: Finished states a failed summary can be re-run from.
_RERUNNABLE = frozenset({SessionStatus.READY, SessionStatus.ANALYZED_DEGRADED})

#: Waiting for a summary: some job must be on its way to them.
_AWAITING_SUMMARY = frozenset({SessionStatus.TRANSCRIBED, SessionStatus.ANALYZING})

#: How long a session must have been still before it counts as stranded.
RESCUE_AFTER = dt.timedelta(minutes=5)


class PipelineService:
    def __init__(
        self,
        *,
        sessions: Repository[Session],
        segments: Repository[Segment],
        jobs: Repository[Job],
        analyses: Repository[ConversationAnalysis],
        blobs: BlobStore,
        driver: TranscriptionDriver,
        analysis: AnalysisService,
        memory: MemoryService,
        tasks: TaskService,
        utterances: UtteranceService | None = None,
        vectors: VectorIndex | None = None,
        actions: ActionEngine,
        follow_ups: FollowUpService | None = None,
        briefing=None,
        people: PersonService | None = None,
        voice: VoiceService | None = None,
        worker_count: int = 1,
        max_attempts: int = 3,
        retry_backoff_s: float = 2.0,
    ) -> None:
        self._retry_backoff_s = max(0.0, retry_backoff_s)
        self._sessions = sessions
        self._segments = segments
        self._jobs = jobs
        self._analyses = analyses
        self._blobs = blobs
        self._driver = driver
        self._analysis = analysis
        self._memory = memory
        self._tasks = tasks
        # Optional so existing call sites keep working; with no service
        # the index is simply not built, and `scripts/rebuild_utterances.py`
        # can fill it in later from stored segments.
        self._utterances = utterances
        self._vectors = vectors
        self._actions = actions
        self._follow_ups = follow_ups
        # Optional: names for the transcriber. Without it each segment is
        # transcribed with only the names heard earlier in its conversation.
        self._people = people
        # Optional: who said each line, by voice. Without it (or without an
        # enrolled voice) lines simply carry no speaker.
        self._voice = voice
        #: Optional: used to tell the user their conversation is ready.
        self._briefing = briefing
        self._worker_count = max(1, worker_count)
        self._max_attempts = max(1, max_attempts)

        self._queue: asyncio.Queue[str] = asyncio.Queue()
        self._workers: list[asyncio.Task[None]] = []
        #: Jobs waiting out a rate limit without holding a worker.
        self._waiting: set[asyncio.Task[None]] = set()
        self._session_locks: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    # --- lifecycle --------------------------------------------------------

    async def start(self) -> None:
        if self._workers:
            return
        for index in range(self._worker_count):
            self._workers.append(
                asyncio.create_task(self._worker_loop(index), name=f"pipeline-{index}")
            )
        log_event(logger, "pipeline.started", workers=self._worker_count)

    async def stop(self) -> None:
        for waiting in list(self._waiting):
            waiting.cancel()
        for task in self._workers:
            task.cancel()
        for task in self._workers:
            try:
                await task
            except asyncio.CancelledError:
                pass
        self._workers.clear()
        log_event(logger, "pipeline.stopped")

    async def requeue_unfinished(self) -> int:
        """Re-enqueue jobs left behind by a crash. Returns how many."""
        requeued = 0
        for job in await self._jobs.list():
            if job.status in (JobStatus.PENDING, JobStatus.RUNNING):
                job.status = JobStatus.PENDING
                job.touch()
                await self._jobs.put(job)
                if job.type is JobType.ANALYZE_SESSION:
                    # The stopped server left the session in ANALYZING, and
                    # the job would see that, do nothing and call itself
                    # done. A 2 h 40 min recording stayed on "Understanding"
                    # for a day this way.
                    await self._rollback_analysis(job.session_id)
                self._queue.put_nowait(job.id)
                requeued += 1
        if requeued:
            log_event(logger, "pipeline.requeued", count=requeued)
        return requeued

    async def rescue_stranded(self) -> int:
        """Restart summaries that no job is working on. Returns how many.

        A session waiting for its summary (TRANSCRIBED or ANALYZING) must
        have a live job. One without will wait for ever, whatever the cause,
        so this looks for the state itself rather than for a known cause.
        """
        waiting = [
            session
            for session in await self._sessions.list()
            if session.status in _AWAITING_SUMMARY and session.transcript
        ]
        if not waiting:
            return 0
        live = {
            job.session_id
            for job in await self._jobs.list()
            if job.status in (JobStatus.PENDING, JobStatus.RUNNING)
        }
        rescued = 0
        for session in waiting:
            if session.id in live:
                continue
            # A job is stored just after its session changes, and finishes
            # just before: leave anything that moved moments ago.
            if utc_now() - session.updated_at < RESCUE_AFTER:
                continue
            await self._rollback_analysis(session.id)
            await self.enqueue_analysis(session.id)
            rescued += 1
            log_event(logger, "pipeline.rescued", session_id=session.id)
        return rescued

    async def retry_degraded(
        self, *, max_retries: int = 4, within: dt.timedelta = dt.timedelta(days=3)
    ) -> int:
        """Run a failed analysis again, without anyone pressing Try again.

        A summary that failed because a provider was down or busy usually
        works an hour later. Recent conversations only, and at most
        `max_retries` times each. Returns how many were re-queued.
        """
        cutoff = dt.datetime.now(dt.UTC) - within
        queued = 0
        for session in await self._sessions.list():
            if (
                session.status not in _RERUNNABLE
                or not session.transcript
                or session.analysis_auto_retries >= max_retries
                or session.updated_at < cutoff
            ):
                continue
            analysis = await self._analyses.get(session.id)
            if analysis is None or not analysis.degraded:
                continue
            async with self._session_locks[session.id]:
                fresh = await self._sessions.get(session.id)
                if fresh is None or fresh.status not in _RERUNNABLE:
                    continue
                fresh.status = SessionStatus.TRANSCRIBED
                fresh.failed_stage = None
                fresh.error = None
                fresh.analysis_auto_retries += 1
                fresh.touch()
                await self._sessions.put(fresh)
            await self.enqueue_analysis(session.id)
            queued += 1
            log_event(
                logger,
                "pipeline.analysis_auto_retry",
                session_id=session.id,
                attempt=fresh.analysis_auto_retries,
            )
        return queued

    @property
    def pending_jobs(self) -> int:
        return self._queue.qsize()

    async def drain(self) -> None:
        """Wait until every queued job has been processed (used by tests)."""
        await self._queue.join()

    # --- enqueueing -------------------------------------------------------

    async def enqueue_segment(self, segment: Segment) -> Job:
        return await self._enqueue(
            Job(
                type=JobType.TRANSCRIBE_SEGMENT,
                session_id=segment.session_id,
                segment_id=segment.id,
            )
        )

    async def enqueue_finalize(self, session_id: str) -> Job:
        return await self._enqueue(
            Job(type=JobType.FINALIZE_SESSION, session_id=session_id)
        )

    async def enqueue_analysis(self, session_id: str) -> Job:
        return await self._enqueue(
            Job(type=JobType.ANALYZE_SESSION, session_id=session_id)
        )

    async def _enqueue(self, job: Job) -> Job:
        await self._jobs.put(job)
        self._queue.put_nowait(job.id)
        log_event(
            logger,
            "pipeline.enqueued",
            job_id=job.id,
            job_type=job.type.value,
            session_id=job.session_id,
            segment_id=job.segment_id,
        )
        return job

    # --- worker -----------------------------------------------------------

    async def _worker_loop(self, index: int) -> None:
        while True:
            job_id = await self._queue.get()
            try:
                await self._run_job(job_id)
            except asyncio.CancelledError:
                raise
            except Exception:  # pragma: no cover - last-resort guard
                logger.exception(
                    "pipeline worker %s crashed on job %s", index, job_id
                )
            finally:
                # Exactly once per successful `get`, including on cancellation,
                # so `drain()` cannot hang or under-count.
                self._queue.task_done()

    async def _run_job(self, job_id: str) -> None:
        job = await self._jobs.get(job_id)
        if job is None or job.status is JobStatus.DONE:
            return

        job.status = JobStatus.RUNNING
        job.attempts += 1
        job.started_at = utc_now()
        job.touch()
        await self._jobs.put(job)

        # Its own conversation is always in view, private or not, and no other
        # private one is: nothing said in private can be merged into it.
        try:
            with showing_private(only=job.session_id):
                if job.type is JobType.TRANSCRIBE_SEGMENT:
                    await self._transcribe_segment(job)
                elif job.type is JobType.ANALYZE_SESSION:
                    await self._analyze_session(job.session_id)
                elif job.type is JobType.DRAFT_FOLLOW_UPS:
                    await self._draft_follow_ups(job.session_id)
                else:
                    await self._finalize_session(job.session_id)
        except (TranscriptionError, LLMError) as exc:
            await self._handle_failure(job, str(exc), retryable=exc.retryable)
            return
        except Exception as exc:  # unexpected: do not retry blindly
            await self._handle_failure(job, repr(exc), retryable=False)
            return

        job.status = JobStatus.DONE
        job.finished_at = utc_now()
        job.last_error = None
        job.touch()
        await self._jobs.put(job)

    async def _handle_failure(
        self, job: Job, message: str, *, retryable: bool
    ) -> None:
        limit = (
            max(self._max_attempts, ANALYSIS_ATTEMPTS)
            if job.type is JobType.ANALYZE_SESSION
            else self._max_attempts
        )
        can_retry = retryable and job.attempts < limit
        job.last_error = message
        job.status = JobStatus.PENDING if can_retry else JobStatus.FAILED
        job.touch()
        if not can_retry:
            job.finished_at = utc_now()
        await self._jobs.put(job)

        log_event(
            logger,
            "pipeline.job_failed",
            job_id=job.id,
            job_type=job.type.value,
            session_id=job.session_id,
            segment_id=job.segment_id,
            attempts=job.attempts,
            will_retry=can_retry,
            reason=message[:200],
        )

        if can_retry:
            # Rate limits are the most common retryable failure, and retrying
            # instantly just burns the remaining attempts. With a single
            # worker this sleep also throttles the queue, which is what we
            # want while the provider is saying "slow down".
            backoff = self._retry_backoff_s * (2 ** (job.attempts - 1))
            if job.type is JobType.DRAFT_FOLLOW_UPS and backoff > 0:
                # The provider needs a minute, not seconds, and a draft must
                # not hold up a transcription meanwhile. If the server stops
                # first, the job is PENDING and is picked up on restart.
                self._requeue_later(job.id, backoff * DRAFT_PATIENCE)
                return
            if job.type is JobType.ANALYZE_SESSION and backoff > 0:
                # Rewind first (see below), then wait without holding up
                # the queue: transcriptions of other recordings go on.
                await self._rollback_analysis(job.session_id)
                self._requeue_later(job.id, backoff * ANALYSIS_PATIENCE)
                return
            if backoff > 0:
                log_event(
                    logger,
                    "pipeline.retry_backoff",
                    job_id=job.id,
                    seconds=round(backoff, 1),
                )
                await asyncio.sleep(backoff)
            if job.type is JobType.ANALYZE_SESSION:
                # The failed attempt left the session in ANALYZING, where the
                # stage's own guard clause would make the retry a silent no-op
                # and strand the session. Rewind so the retry can actually run.
                await self._rollback_analysis(job.session_id)
            self._queue.put_nowait(job.id)
            return

        if job.type is JobType.TRANSCRIBE_SEGMENT and job.segment_id:
            segment = await self._segments.get(job.segment_id)
            if segment is not None:
                segment.status = SegmentStatus.FAILED
                segment.error = message[:500]
                segment.touch()
                await self._segments.put(segment)
            await self._maybe_finalize(job.session_id)
        elif job.type is JobType.ANALYZE_SESSION:
            # The transcript is safe; only the analysis stage failed. Record it
            # as degraded rather than failing the whole session, so the user
            # keeps the conversation and can retry analysis later.
            await self._mark_analysis_degraded(job.session_id, message)
        elif job.type is JobType.DRAFT_FOLLOW_UPS:
            pass  # The conversation is complete without it; already logged.
        else:
            await self._fail_session(job.session_id, "finalize", message)

    def _requeue_later(self, job_id: str, seconds: float) -> None:
        async def wait() -> None:
            await asyncio.sleep(seconds)
            self._queue.put_nowait(job_id)

        task = asyncio.create_task(wait(), name=f"requeue-{job_id}")
        self._waiting.add(task)
        task.add_done_callback(self._waiting.discard)

    # --- stages -----------------------------------------------------------

    async def _transcribe_segment(self, job: Job) -> None:
        assert job.segment_id is not None
        segment = await self._segments.get(job.segment_id)
        if segment is None or segment.status is SegmentStatus.TRANSCRIBED:
            return

        # Before paying for it. The device gate is the first line of defence
        # and does not run everywhere - iOS has no native capture service, an
        # older installed build has no gate, and every gate fails open when
        # metering is unavailable. A near-silent segment reaching Whisper
        # does not come back empty; it comes back invented.
        verdict = gate.decide(
            duration_s=segment.duration_s,
            speech_ms=segment.speech_ms,
            peak=segment.peak,
        )
        if verdict.skipped:
            segment.status = SegmentStatus.SKIPPED
            segment.skip_reason = verdict.reason
            segment.skip_detail = verdict.detail
            segment.text = None
            segment.touch()
            await self._segments.put(segment)
            log_event(
                logger,
                "segment.skipped",
                segment_id=segment.id,
                reason=verdict.reason,
                duration_s=segment.duration_s,
                speech_ms=segment.speech_ms,
                peak=segment.peak,
            )
            # The session may already be closed and waiting on this segment.
            await self._maybe_finalize(segment.session_id)
            return

        segment.status = SegmentStatus.TRANSCRIBING
        segment.touch()
        await self._segments.put(segment)

        audio = await self._blobs.get(segment.blob_key)
        filename = segment.blob_key.rsplit("/", 1)[-1]
        result = await self._driver.transcribe(
            audio,
            filename=filename,
            vocabulary=await self._vocabulary_for(segment),
        )

        # Whisper does not return nothing for silence - it invents. A quiet
        # segment comes back as ". Thank you." or, observed on the first
        # real morning, "Oh, I'm going to interview you tomorrow.", which
        # is a fabricated commitment sitting next to a real one. Blanking
        # it here keeps it out of extraction entirely.
        #
        # The segment stays TRANSCRIBED rather than becoming an error: the
        # audio was captured and processed successfully, and there turned
        # out to be no speech in it. That is "silent", not "failed", and
        # the capture receipt depends on the difference.
        invented = hallucination.is_hallucinated(result.text)
        segment.language = result.language
        # Declared before the branch: the log line below reports it either
        # way, and a segment rejected whole never reaches the span judges.
        review = confidence.Review()
        secrets: Counter[str] = Counter()

        if invented:
            segment.text = ""
            segment.spans = []
        else:
            # The segment as a whole is real, but Whisper mixes invention
            # INTO real audio: a minute of patchy speech comes back with
            # genuine sentences and a caption sign-off among them. Judging
            # only the whole segment left 12.8% of the utterance index as
            # known filler, some of it labelled `commitment` and shown to
            # the user as something they had agreed to.
            #
            # Each span is judged on its own complete text, by the same
            # rules. A span is kept whole or dropped whole.
            #
            # Two judges run, model first. `confidence.py` reads what Whisper
            # itself reported about each decode window - whether it heard
            # speech at all, and whether the text it produced is mostly its
            # own echo. That is acoustic evidence about this audio, so it
            # outranks `hallucination.py`, which can only recognise inventions
            # it has a pattern for. The repetition loop that prompted this
            # ("What's up?" four times on a two-second clock) is invisible to
            # the pattern list and obvious in the compression ratio.
            trusted, review = confidence.review(result.spans)
            segment.spans = hallucination.clean_spans(trusted)
            dropped = len(result.spans) - len(segment.spans)
            if dropped and segment.spans:
                # Rebuild so the stored transcript and the spans agree.
                # Leaving `text` as the original would feed the discarded
                # sentences back into extraction by the other route.
                segment.text = " ".join(
                    span.text.strip() for span in segment.spans
                ).strip()
            elif dropped and result.spans:
                # Every span was invented: the segment had no real speech
                # in it after all, whatever the whole-text rule concluded.
                segment.text = ""
            else:
                segment.text = result.text

            # Secrets said aloud go before the segment is first stored, so no
            # copy of them is ever written: not the segment, not the session
            # transcript joined from it, nothing derived. See redaction.py.
            context = await self._previous_tail(segment)
            if segment.spans:
                segment.spans, secrets = redaction.redact_spans(
                    segment.spans, context=context
                )
                if secrets:
                    segment.text = " ".join(
                        span.text.strip() for span in segment.spans
                    ).strip()
            elif segment.text:
                redacted = redaction.redact(segment.text, context=context)
                segment.text, secrets = redacted.text, redacted.found
        if segment.spans and self._voice is not None:
            segment.spans = await self._voice.label_spans(
                segment.user_id,
                audio,
                segment.spans,
                conversation=segment.session_id,
                voices_used=max(
                    (
                        voice_number(span.speaker)
                        for other in await self._segments.list(
                            session_id=segment.session_id
                        )
                        for span in other.spans
                    ),
                    default=0,
                ),
            )
        if result.duration_s:
            # Only ever longer. Some models report where the last word ended,
            # and a talk of 58 minutes with quiet stretches became 42.
            segment.duration_s = max(segment.duration_s, result.duration_s)
        segment.status = SegmentStatus.TRANSCRIBED
        segment.error = None
        segment.touch()
        await self._segments.put(segment)

        log_event(
            logger,
            "pipeline.segment_transcribed",
            session_id=segment.session_id,
            segment_id=segment.id,
            provider=result.provider,
            model=result.model,
            char_count=len(segment.text),  # length only, never the text
            # Surfaced so a filter that starts eating real speech is
            # visible in the logs rather than silently deleting it.
            discarded_as_filler=invented,
            # Same reason, for the model's own verdict: counts and reasons
            # only, never the text that was dropped.
            spans_distrusted=review.dropped,
            # Categories and counts only - never what was removed.
            secrets_redacted=dict(secrets) or None,
            distrust_reasons=review.reasons or None,
            # We paid for this request and kept none of it. Alongside
            # `discarded_as_filler`, this is how a filter that starts eating
            # real speech becomes visible before a user reports it.
            kept_nothing=review.dropped_everything,
        )

        await self._maybe_finalize(segment.session_id)

    async def _vocabulary_for(self, segment: Segment) -> tuple[str, ...]:
        """Names this segment is likely to contain; see `vocabulary.py`.

        Best effort by design: a failure here costs accuracy on names, never
        the transcription itself.
        """
        try:
            earlier = sorted(
                (
                    item
                    for item in await self._segments.list(
                        session_id=segment.session_id
                    )
                    if item.seq < segment.seq
                    and item.status is SegmentStatus.TRANSCRIBED
                    and item.text
                ),
                key=lambda item: item.seq,
            )
            known: list[str] = []
            if self._people is not None:
                session = await self._sessions.get(segment.session_id)
                if session is not None:
                    known = [
                        person.canonical_name
                        for person in await self._people.list_people(
                            session.user_id
                        )
                    ]
            return segment_vocabulary(
                earlier_texts=[item.text or "" for item in earlier],
                known_names=known,
            )
        except Exception as exc:  # noqa: BLE001 - never block transcription
            log_event(logger, "transcription.vocabulary_failed", error=repr(exc)[:200])
            return ()

    async def _transcript_of(self, session: Session, transcribed: list[Segment]) -> str:
        """The conversation's text, with voice tags where voices were told.

        A segment whose spans carry speakers is written as tagged lines
        ("[You] ...", "[Pulkit] ..."); one without stays its plain text,
        exactly as before. See `services/voice/speakers.py`.
        """
        names: dict[str, str] = {}
        if self._people is not None and any(has_speakers(s.spans) for s in transcribed):
            try:
                names = {
                    p.id: p.canonical_name
                    for p in await self._people.list_people(session.user_id)
                }
            except Exception:  # noqa: BLE001 - a missing name degrades to "Someone else"
                names = {}
        return transcript_lines(transcribed, names.get)

    async def _open_items(self, session: Session) -> list[str]:
        """Open tasks this conversation seems to touch. Best effort."""
        try:
            return await self._tasks.open_titles_for(
                session.user_id, session.transcript or ""
            )
        except Exception as exc:  # noqa: BLE001 - never block analysis
            log_event(logger, "analysis.open_items_failed", error=repr(exc)[:200])
            return []

    async def _maybe_finalize(self, session_id: str) -> None:
        """Finalize if the session is closed and all segments are terminal."""
        session = await self._sessions.get(session_id)
        if session is None or session.status is not SessionStatus.QUEUED:
            return
        segments = await self._segments.list(session_id=session_id)
        if any(segment.status not in _TERMINAL_SEGMENT for segment in segments):
            return
        await self._finalize_session(session_id)

    async def _finalize_session(self, session_id: str) -> None:
        async with self._session_locks[session_id]:
            session = await self._sessions.get(session_id)
            if session is None or session.status is not SessionStatus.QUEUED:
                return

            segments = sorted(
                await self._segments.list(session_id=session_id),
                key=lambda item: item.seq,
            )
            if any(item.status not in _TERMINAL_SEGMENT for item in segments):
                # Still transcribing. A segment completion will re-trigger this.
                return

            transcribed = [
                item for item in segments if item.status is SegmentStatus.TRANSCRIBED
            ]
            failed = [item for item in segments if item.status is SegmentStatus.FAILED]
            # Only a real failure fails the session. Audio the gate skipped
            # was too quiet to send: that ends as a conversation with nothing
            # in it, not as an error to retry.
            if segments and not transcribed and len(failed) == len(segments):
                await self._fail_session(
                    session_id, "transcription", "all segments failed to transcribe"
                )
                return

            assert_transition(session.status, SessionStatus.TRANSCRIBING)
            session.status = SessionStatus.TRANSCRIBING
            session.touch()
            await self._sessions.put(session)

            session.transcript = await self._transcript_of(session, transcribed)
            if self._voice is not None:
                session.owner_voice_known = await self._voice.knows_owner(
                    session.user_id
                )
                self._voice.end_conversation(session_id)
            session.duration_s = sum(item.duration_s for item in segments)
            session.language = next(
                (item.language for item in transcribed if item.language), None
            )

            assert_transition(session.status, SessionStatus.TRANSCRIBED)
            session.status = SessionStatus.TRANSCRIBED
            session.touch()
            await self._sessions.put(session)

            log_event(
                logger,
                "pipeline.session_transcribed",
                session_id=session_id,
                segment_count=len(segments),
                failed_segments=len(segments) - len(transcribed),
                duration_s=round(session.duration_s, 2),
            )

        # Outside the lock: analysis is a separate job so an LLM failure
        # retries on its own without re-running transcription.
        if session.transcript:
            await self.enqueue_analysis(session_id)
        else:
            await self._complete_session(session_id)

    async def _complete_session(self, session_id: str) -> None:
        """Move a session to READY from wherever it legitimately can."""
        session = await self._sessions.get(session_id)
        if session is None or session.status is SessionStatus.READY:
            return
        assert_transition(session.status, SessionStatus.READY)
        session.status = SessionStatus.READY
        session.touch()
        await self._sessions.put(session)

    async def _analyze_session(self, session_id: str) -> None:
        async with self._session_locks[session_id]:
            session = await self._sessions.get(session_id)
            if session is None or session.status is not SessionStatus.TRANSCRIBED:
                return

            assert_transition(session.status, SessionStatus.ANALYZING)
            session.status = SessionStatus.ANALYZING
            session.touch()
            await self._sessions.put(session)

        # The LLM call happens outside the lock: it is slow, and nothing else
        # touches this session while it sits in ANALYZING.
        analysis = await self._analysis.analyze(
            session, open_items=await self._open_items(session)
        )
        attribute(analysis, session)
        await self._analyses.put(analysis)

        async with self._session_locks[session_id]:
            session = await self._sessions.get(session_id)
            if session is None or session.status is not SessionStatus.ANALYZING:
                return
            target = (
                SessionStatus.ANALYZED_DEGRADED
                if analysis.degraded
                else SessionStatus.ANALYZED
            )
            assert_transition(session.status, target)
            session.status = target
            if analysis.degraded:
                session.failed_stage = "analysis"
                session.error = analysis.degraded_reason
            if analysis.title and not session.title:
                session.title = analysis.title
            session.touch()
            await self._sessions.put(session)

        log_event(
            logger,
            "pipeline.session_analyzed",
            session_id=session_id,
            degraded=analysis.degraded,
            items=len(analysis.items),
            dropped=len(analysis.dropped),
            actionable=len(analysis.actionable_items),
        )

        # Built even when the analysis degraded: the spans and their
        # timestamps are still true, and an index of what was said is useful
        # precisely when the extraction failed.
        await self._build_utterances(session_id, analysis)

        actions: list[Action] = []
        if not analysis.degraded:
            await self._write_memory(session_id, analysis)
            actions = await self._propose_actions(session_id, analysis)

        await self._complete_session(session_id)

        await self._notify(session_id, actions)

        # Its own job: drafting is another model call, so it can be rate
        # limited, and nobody should wait on it to read what was said.
        if self._follow_ups is not None and analysis.items:
            await self._enqueue(
                Job(type=JobType.DRAFT_FOLLOW_UPS, session_id=session_id)
            )
        elif not actions:
            await self._notify_notes(session_id, analysis)

    async def _propose_actions(
        self, session_id: str, analysis: ConversationAnalysis
    ) -> list[Action]:
        """Tasks and proposed actions.

        Like the memory stage this runs inline: both are local and
        deterministic. The action engine only *proposes* - nothing here can
        execute anything.
        """
        session = await self._sessions.get(session_id)
        if session is None or session.status is not SessionStatus.MEMORY_WRITTEN:
            return []

        try:
            tasks = await self._tasks.create_from_analysis(session, analysis)
            actions = await self._actions.propose_from_analysis(
                session, analysis, tasks
            )
            actions += await self._actions.propose_moves(
                session, await self._tasks.moves_in(session, analysis)
            )
        except Exception as exc:  # pragma: no cover - defensive
            logger.exception("action stage failed for session %s", session_id)
            session.failed_stage = "actions"
            session.error = repr(exc)[:500]
            session.touch()
            await self._sessions.put(session)
            return []

        async with self._session_locks[session_id]:
            session = await self._sessions.get(session_id)
            if session is None or session.status is not SessionStatus.MEMORY_WRITTEN:
                return []
            assert_transition(session.status, SessionStatus.ACTIONS_PROPOSED)
            session.status = SessionStatus.ACTIONS_PROPOSED
            session.touch()
            await self._sessions.put(session)

        log_event(
            logger,
            "pipeline.actions_proposed",
            session_id=session_id,
            tasks=len(tasks),
            actions=len(actions),
        )

        return actions

    async def _draft_follow_ups(self, session_id: str) -> None:
        """Messages to the other people. An LLM failure is retried by the job."""
        session = await self._sessions.get(session_id)
        analysis = await self._analyses.get(session_id)
        if self._follow_ups is None or session is None or analysis is None:
            return
        drafts = await self._follow_ups.propose(session, analysis)
        await self._notify(session_id, drafts)
        if not drafts:
            # Only now is it certain there is nothing to approve.
            await self._notify_notes(session_id, analysis)

    async def _notify_notes(
        self, session_id: str, analysis: ConversationAnalysis
    ) -> None:
        """Best-effort, like `_notify`."""
        session = await self._sessions.get(session_id)
        if self._briefing is None or session is None:
            return
        try:
            await self._briefing.notify_notes_ready(session, analysis)
        except Exception:  # pragma: no cover - defensive
            logger.exception("failed to notify about session %s", session_id)

    async def _notify(self, session_id: str, actions: list[Action]) -> None:
        # Best-effort: a failed notification must never fail a conversation
        # that has already been analysed and stored.
        if self._briefing is None or not actions:
            return
        try:
            await self._briefing.notify_actions_ready(
                actions[0].user_id, len(actions), actions
            )
        except Exception:  # pragma: no cover - defensive
            logger.exception("failed to notify about session %s", session_id)

    async def _previous_tail(self, segment: Segment) -> list[str]:
        """The last lines of the segment before this one, as redaction context.

        A cue ("read me the OTP") can end one upload and its answer start the
        next. Those lines are already redacted, which costs nothing: the cue
        is a word, and only the secret itself was removed.
        """
        earlier = [
            other
            for other in await self._segments.list(session_id=segment.session_id)
            if other.seq < segment.seq and other.spans
        ]
        if not earlier:
            return []
        previous = max(earlier, key=lambda other: other.seq)
        return [span.text for span in previous.spans[-redaction.CUE_REACH :]]

    async def _build_utterances(
        self, session_id: str, analysis: ConversationAnalysis
    ) -> None:
        """Rebuild the utterance index for this session.

        Never fails the pipeline: this is a derived index that can be rebuilt
        from stored segments at any time, so losing it costs a script run.
        Failing a session over it would cost the recording.
        """
        if self._utterances is None:
            return
        try:
            session = await self._sessions.get(session_id)
            if session is None:
                return
            segments = await self._segments.list(session_id=session_id)
            built = await self._utterances.rebuild_for_session(
                session, segments, analysis
            )
        except Exception as exc:  # pragma: no cover - defensive
            log_event(
                logger,
                "pipeline.utterances_failed",
                session_id=session_id,
                error=str(exc),
            )
            return
        await self._warm_vectors(session, built)

    async def _warm_vectors(self, session: Session, built: list[Utterance]) -> None:
        """Embed a conversation's sentences now, so its first question is fast.

        Only latency rides on this: retrieval syncs the index itself, so a
        failure here (model missing, still loading) costs nothing but speed.
        The session's old sentence vectors are dropped first - a re-analysis
        rebuilds utterances under new ids.
        """
        if self._vectors is None:
            return
        try:
            await self._vectors.forget(
                session.user_id, prefixes=[vector_key("u", session.id) + ":"]
            )
            await self._vectors.sync(
                session.user_id,
                {
                    vector_key("u", session.id, u.id): searchable(u.text)
                    for u in built
                },
                prune=False,
            )
        except Exception as exc:  # noqa: BLE001 - latency only, see above
            log_event(
                logger,
                "pipeline.vectors_deferred",
                session_id=session.id,
                error=f"{type(exc).__name__}: {exc}",
            )

    async def _write_memory(
        self, session_id: str, analysis: ConversationAnalysis
    ) -> None:
        """Memory stage.

        Runs inline rather than as its own job: it is local, deterministic and
        fast, so there is no outage to retry around. A failure here must not
        cost the analysis, so it degrades to a logged warning.
        """
        session = await self._sessions.get(session_id)
        if session is None or session.status is not SessionStatus.ANALYZED:
            return

        try:
            result = await self._memory.write_from_analysis(session, analysis)
        except Exception as exc:  # pragma: no cover - defensive
            logger.exception("memory stage failed for session %s", session_id)
            session.failed_stage = "memory"
            session.error = repr(exc)[:500]
            session.touch()
            await self._sessions.put(session)
            return

        async with self._session_locks[session_id]:
            session = await self._sessions.get(session_id)
            if session is None or session.status is not SessionStatus.ANALYZED:
                return
            assert_transition(session.status, SessionStatus.MEMORY_WRITTEN)
            session.status = SessionStatus.MEMORY_WRITTEN
            session.touch()
            await self._sessions.put(session)

        log_event(
            logger,
            "pipeline.memory_written",
            session_id=session_id,
            created=len(result.created),
            updated=len(result.updated),
            conflicted=len(result.conflicted),
        )

    async def _rollback_analysis(self, session_id: str) -> None:
        """Return a session from ANALYZING to TRANSCRIBED so a retry can run."""
        async with self._session_locks[session_id]:
            session = await self._sessions.get(session_id)
            if session is None or session.status is not SessionStatus.ANALYZING:
                return
            assert_transition(session.status, SessionStatus.TRANSCRIBED)
            session.status = SessionStatus.TRANSCRIBED
            session.touch()
            await self._sessions.put(session)

    async def _mark_analysis_degraded(self, session_id: str, reason: str) -> None:
        async with self._session_locks[session_id]:
            session = await self._sessions.get(session_id)
            if session is None or session.status is not SessionStatus.ANALYZING:
                return
            assert_transition(session.status, SessionStatus.ANALYZED_DEGRADED)
            session.status = SessionStatus.ANALYZED_DEGRADED
            session.failed_stage = "analysis"
            session.error = reason[:500]
            session.touch()
            await self._sessions.put(session)

        await self._analyses.put(
            ConversationAnalysis(
                id=session_id,
                session_id=session_id,
                degraded=True,
                degraded_reason=reason[:500],
            )
        )
        log_event(
            logger,
            "pipeline.analysis_degraded",
            session_id=session_id,
            reason=reason[:200],
        )
        await self._complete_session(session_id)

    async def _fail_session(
        self, session_id: str, stage: str, reason: str
    ) -> None:
        session = await self._sessions.get(session_id)
        if session is None or session.status is SessionStatus.READY:
            return
        session.status = SessionStatus.FAILED
        session.failed_stage = stage
        session.error = reason[:500]
        session.retry_count += 1
        session.touch()
        await self._sessions.put(session)
        log_event(
            logger,
            "pipeline.session_failed",
            session_id=session_id,
            stage=stage,
            reason=reason[:200],
        )
