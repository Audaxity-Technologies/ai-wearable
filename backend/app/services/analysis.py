"""Transcript -> structured conversation analysis.

The pipeline stage that turns text into meaning. Four guarantees, in order:

1. **Schema-first.** The response is validated against `RawAnalysis`. A failure
   gets exactly one repair attempt with the validator error fed back.
2. **Never crash the pipeline.** If repair also fails, the session is marked
   degraded and the transcript is kept. A bad model response must never cost
   the user their conversation.
3. **Nothing invented.** Every item's `source_quote` is checked against the
   transcript. Items that fail are dropped and recorded in `dropped`, so a
   prompt regression is visible rather than silent.
4. **Dates resolved in code.** The model supplies the phrase; `core.dates`
   resolves it against the session's own start time and timezone.

Those four are guards: they catch what cannot be verified. They cannot catch a
real sentence, correctly quoted, that should never have become a fact — only
the person who was there can, and when they delete it we feed that back here as
a negative example (`services/rejections.py`). With no rejections on record the
prompt is byte-identical to what it was before that existed.
"""

from __future__ import annotations

import json
from typing import TYPE_CHECKING

from pydantic import ValidationError as PydanticValidationError

from app.core.dates import resolve_due
from app.core.logging import get_logger, log_event
from app.core.text import extract_json_object, normalise, verify_quote
from app.core.time_utils import session_now
from app.models.analysis import (
    AnalysisItem,
    ConversationAnalysis,
    DroppedItem,
    DueDate,
    Participant,
    RawAnalysis,
)
from app.models.domain import Session
from app.services.llm.base import LLMDriver
from app.services.llm.prompts import (
    REJECTED_BLOCK,
    REPAIR_TEMPLATE,
    SYSTEM_PROMPT,
    USER_TEMPLATE,
)

if TYPE_CHECKING:  # pragma: no cover
    from app.services.rejections import RejectionService

logger = get_logger(__name__)

#: Transcripts shorter than this are not worth an LLM call.
MIN_TRANSCRIPT_CHARS = 20


class AnalysisService:
    def __init__(
        self,
        *,
        driver: LLMDriver,
        rejections: "RejectionService | None" = None,
    ) -> None:
        self._driver = driver
        # Optional: without it extraction behaves exactly as it did before
        # rejections were recorded, which is also the behaviour for a user
        # who has never deleted anything.
        self._rejections = rejections

    async def _rejected_block(self, user_id: str) -> str:
        """The negative-example block, or an empty string when there is none.

        Empty rather than absent-but-formatted: `USER_TEMPLATE` is written so
        that an empty value reproduces the previous prompt exactly, which is
        what lets a regression be reproduced against a user with no history.
        """
        if self._rejections is None or not user_id:
            return ""
        examples = await self._rejections.examples(user_id)
        if not examples:
            return ""
        log_event(
            logger,
            "analysis.negative_examples",
            user_id=user_id,
            count=len(examples),
        )
        return REJECTED_BLOCK.format(
            examples="\n".join(f"- {example}" for example in examples)
        )

    async def analyze(self, session: Session) -> ConversationAnalysis:
        transcript = (session.transcript or "").strip()
        if len(transcript) < MIN_TRANSCRIPT_CHARS:
            return ConversationAnalysis(
                id=session.id,
                session_id=session.id,
                degraded=True,
                degraded_reason="Transcript too short to analyse",
                provider=self._driver.name,
            )

        anchor = session_now(session.started_at, session.tz)
        user_prompt = USER_TEMPLATE.format(
            recorded_on=anchor.date().isoformat(),
            weekday=anchor.strftime("%A"),
            tz=session.tz,
            transcript=transcript,
            rejected=await self._rejected_block(session.user_id),
        )

        response = await self._driver.complete_json(
            system=SYSTEM_PROMPT, user=user_prompt
        )
        raw, error, repaired = await self._parse_with_repair(
            response.text, user_prompt
        )

        if raw is None:
            log_event(
                logger,
                "analysis.degraded",
                session_id=session.id,
                reason=(error or "unknown")[:200],
            )
            return ConversationAnalysis(
                id=session.id,
                session_id=session.id,
                degraded=True,
                degraded_reason=error,
                provider=response.provider,
                model=response.model,
                repair_attempted=True,
            )

        analysis = self._build(
            session=session,
            raw=raw,
            transcript=transcript,
            provider=response.provider,
            model=response.model,
            repaired=repaired,
        )

        # A quote that cannot be found in the transcript means the item is
        # unverifiable, and dropping it is the right call - that guard is
        # what stops the model inventing commitments. But the model is not
        # deterministic even at temperature 0 with a fixed seed (Groq's
        # seed is best effort), so the SAME transcript can produce a quote
        # that verifies on one call and not on the next.
        #
        # That happened on a real recording: one commitment, one dropped
        # item, no actions, no reminder, and nothing on screen to say why.
        # Re-running the identical prompt returned a quote that matched
        # perfectly.
        #
        # So ask once more before giving up. The guard is unchanged - the
        # second answer's quotes are checked exactly as harshly - and the
        # better of the two is kept. A transcript that genuinely supports
        # no verifiable item still ends up with none.
        if analysis.dropped and not analysis.items:
            retried = await self._retry_extraction(
                session=session,
                user_prompt=user_prompt,
                transcript=transcript,
            )
            if retried is not None and len(retried.items) > len(
                analysis.items
            ):
                log_event(
                    logger,
                    "analysis.recovered_on_retry",
                    session_id=session.id,
                    items=len(retried.items),
                    previously_dropped=len(analysis.dropped),
                )
                analysis = retried

        log_event(
            logger,
            "analysis.completed",
            session_id=session.id,
            provider=response.provider,
            model=response.model,
            items=len(analysis.items),
            dropped=len(analysis.dropped),
            repaired=repaired,
        )
        return analysis

    async def _retry_extraction(
        self,
        *,
        session: Session,
        user_prompt: str,
        transcript: str,
    ) -> ConversationAnalysis | None:
        """Ask the model once more with the identical prompt.

        Identical on purpose. The first answer was not wrong in a way we
        can describe back to it - the quote simply did not appear in the
        transcript - so there is nothing useful to add, and changing the
        prompt would make this a different question rather than a second
        attempt at the same one.

        Returns None on any failure, because a retry that goes wrong must
        never be worse than not having retried.
        """
        try:
            response = await self._driver.complete_json(
                system=SYSTEM_PROMPT, user=user_prompt
            )
            raw, _error, repaired = await self._parse_with_repair(
                response.text, user_prompt
            )
            if raw is None:
                return None
            return self._build(
                session=session,
                raw=raw,
                transcript=transcript,
                provider=response.provider,
                model=response.model,
                repaired=repaired,
            )
        except Exception as exc:  # noqa: BLE001 - a retry must not throw
            log_event(
                logger,
                "analysis.retry_failed",
                session_id=session.id,
                reason=str(exc)[:200],
            )
            return None

    # --- parsing ----------------------------------------------------------

    async def _parse_with_repair(
        self, text: str, user_prompt: str
    ) -> tuple[RawAnalysis | None, str | None, bool]:
        """Parse, and on failure retry once with the error fed back."""
        raw, error = self._parse(text)
        if raw is not None:
            return raw, None, False

        repair_prompt = (
            user_prompt
            + "\n\n"
            + REPAIR_TEMPLATE.format(error=error, previous=text[:2000])
        )
        try:
            retry = await self._driver.complete_json(
                system=SYSTEM_PROMPT, user=repair_prompt
            )
        except Exception as exc:  # the repair call itself failed
            return None, f"{error}; repair call failed: {exc}", True

        repaired_raw, repair_error = self._parse(retry.text)
        if repaired_raw is not None:
            return repaired_raw, None, True
        return None, f"{error}; repair also failed: {repair_error}", True

    @staticmethod
    def _parse(text: str) -> tuple[RawAnalysis | None, str | None]:
        candidate = extract_json_object(text or "")
        try:
            payload = json.loads(candidate)
        except json.JSONDecodeError as exc:
            return None, f"Response is not valid JSON: {exc}"
        if not isinstance(payload, dict):
            return None, "Response JSON is not an object"
        try:
            return RawAnalysis.model_validate(payload), None
        except PydanticValidationError as exc:
            return None, f"Schema validation failed: {exc.errors()}"

    # --- assembly ---------------------------------------------------------

    def _build(
        self,
        *,
        session: Session,
        raw: RawAnalysis,
        transcript: str,
        provider: str,
        model: str,
        repaired: bool,
    ) -> ConversationAnalysis:
        anchor = session_now(session.started_at, session.tz)
        items: list[AnalysisItem] = []
        dropped: list[DroppedItem] = []
        seen: set[tuple[str, str]] = set()

        # Prompt rule 13: spans the model judged to be a TV, an advert or a
        # bystander. Recorded, not deleted, so over-suppression shows up in
        # the integrity receipt. Each one is held to the same standard as an
        # item: if it is not in the transcript, the model invented it and we
        # ignore the claim rather than hiding real speech on its word.
        media: set[str] = set()
        for quote in raw.media_quotes:
            cleaned = quote.strip()
            if not cleaned or not verify_quote(cleaned, transcript):
                continue
            media.add(normalise(cleaned))
            dropped.append(
                DroppedItem(
                    title=cleaned[:60],
                    reason="media: not part of the user's conversation",
                    source_quote=cleaned,
                )
            )

        for candidate in raw.items:
            if media and normalise(candidate.source_quote) in media:
                # The model both suppressed a span and extracted from it.
                # Suppression wins: it is the more specific judgement.
                dropped.append(
                    DroppedItem(
                        title=candidate.title,
                        reason="media: not part of the user's conversation",
                        source_quote=candidate.source_quote,
                    )
                )
                continue

            if not verify_quote(candidate.source_quote, transcript):
                # The model produced something it cannot point at. Drop it.
                dropped.append(
                    DroppedItem(
                        title=candidate.title,
                        reason="source_quote not found in transcript",
                        source_quote=candidate.source_quote,
                    )
                )
                continue

            key = (candidate.title.strip().lower(), candidate.owner.lower())
            if key in seen:
                dropped.append(
                    DroppedItem(
                        title=candidate.title,
                        reason="duplicate of an earlier item",
                        source_quote=candidate.source_quote,
                    )
                )
                continue
            seen.add(key)

            resolved = resolve_due(candidate.due_raw, anchor)
            items.append(
                AnalysisItem(
                    title=candidate.title,
                    act=candidate.act,
                    owner=candidate.owner,
                    source_quote=candidate.source_quote,
                    project=candidate.project,
                    confidence=candidate.confidence,
                    supersedes=candidate.supersedes,
                    due=DueDate(
                        raw=candidate.due_raw,
                        date=resolved.date,
                        time=resolved.time,
                        resolution=resolved.resolution,
                    ),
                )
            )

        if dropped:
            log_event(
                logger,
                "analysis.items_dropped",
                session_id=session.id,
                count=len(dropped),
                reasons=sorted({item.reason for item in dropped}),
            )

        return ConversationAnalysis(
            id=session.id,
            session_id=session.id,
            title=raw.title.strip(),
            summary=raw.summary.strip(),
            participants=[
                Participant(name=person.name, speaking=person.speaking)
                for person in raw.participants
            ],
            projects=[value.strip() for value in raw.projects if value.strip()],
            topics=[value.strip() for value in raw.topics if value.strip()],
            items=items,
            dropped=dropped,
            provider=provider,
            model=model,
            repair_attempted=repaired,
        )
