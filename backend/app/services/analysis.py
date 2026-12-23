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

import asyncio
import json
from collections.abc import Sequence
from typing import TYPE_CHECKING

from pydantic import ValidationError as PydanticValidationError

from app.core.dates import part_of_day, resolve_due
from app.core.errors import LLMError
from app.core.logging import get_logger, log_event
from app.core.text import extract_json_object, normalise, verify_quote
from app.core.time_utils import session_now
from app.models.analysis import (
    AnalysisItem,
    ConversationAnalysis,
    DateResolution,
    DroppedItem,
    DueDate,
    Note,
    Participant,
    RawAnalysis,
)
from app.models.domain import Session
from app.services.llm.base import LLMDriver
from app.services.meant import fold_alarms, is_example
from app.services.llm.prompts import (
    EARLIER_BLOCK,
    OPEN_ITEMS_BLOCK,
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

#: Longest transcript read in one call: about 18 minutes of speech. One call
#: over a two-hour meeting misses more of what was said the longer it gets,
#: so a longer conversation is read in windows of this size instead.
WINDOW_CHARS = 16_000

#: How long a failed window waits before its one more try.
WINDOW_RETRY_S = 20.0

#: How much of the previous window each window is shown, for context.
CARRY_CHARS = 1_500


def split_windows(transcript: str, limit: int = WINDOW_CHARS) -> list[str]:
    """Cut a transcript into windows at segment (line) boundaries.

    Segments are joined with newlines, so a cut there never splits a
    sentence the transcriber kept together. A single line longer than the
    limit is cut at the last sentence end before it.
    """
    lines: list[str] = []
    for line in transcript.split("\n"):
        while len(line) > limit:
            cut = line.rfind(". ", 0, limit)
            cut = cut + 1 if cut > 0 else limit
            lines.append(line[:cut].strip())
            line = line[cut:].strip()
        if line.strip():
            lines.append(line.strip())

    windows: list[str] = []
    current: list[str] = []
    size = 0
    for line in lines:
        if current and size + len(line) + 1 > limit:
            windows.append("\n".join(current))
            current, size = [], 0
        current.append(line)
        size += len(line) + 1
    if current:
        windows.append("\n".join(current))
    return windows or [transcript]


def tail(text: str, chars: int = CARRY_CHARS) -> str:
    """The end of a window, starting at a word boundary."""
    if len(text) <= chars:
        return text
    cut = text[-chars:]
    space = cut.find(" ")
    return cut[space + 1 :] if 0 <= space < 40 else cut


def _merged_kind(kinds: list[str]) -> str:
    """A long recording is one kind: the most specific any window saw."""
    for kind in ("learning", "meeting"):
        if kind in kinds:
            return kind
    return "conversation"


def merge_parts(
    session: Session, parts: list[ConversationAnalysis]
) -> ConversationAnalysis:
    """One analysis out of several windows of the same conversation."""
    usable = [part for part in parts if not part.degraded] or parts
    items: list[AnalysisItem] = []
    seen_titles: set[tuple[str, str]] = set()
    seen_quotes: set[str] = set()
    for part in usable:
        for item in part.items:
            key = (normalise(item.title), item.act.value)
            quote = normalise(item.source_quote)
            if key in seen_titles or (quote and quote in seen_quotes):
                continue
            seen_titles.add(key)
            seen_quotes.add(quote)
            items.append(item)

    participants: dict[str, Participant] = {}
    for part in usable:
        for person in part.participants:
            known = participants.get(person.name)
            if known is None:
                participants[person.name] = person.model_copy()
            elif person.speaking:
                known.speaking = True

    def union(values: list[list[str]]) -> list[str]:
        return list(dict.fromkeys(v for group in values for v in group))

    failed = sum(1 for part in parts if part.degraded)
    last = parts[-1]
    return ConversationAnalysis(
        id=session.id,
        session_id=session.id,
        title=next((part.title for part in usable if part.title), ""),
        summary=" ".join(part.summary for part in usable if part.summary),
        participants=list(participants.values()),
        projects=union([part.projects for part in usable]),
        topics=union([part.topics for part in usable]),
        items=items,
        kind=_merged_kind([part.kind for part in usable]),
        notes=[note for part in usable for note in part.notes],
        dropped=[d for part in parts for d in part.dropped],
        # Degraded only when nothing could be read. A failed window is
        # named, so a partial analysis is never mistaken for a full one.
        degraded=failed == len(parts),
        degraded_reason=(
            f"{failed} of {len(parts)} parts of this conversation could not be analysed"
            if failed
            else None
        ),
        provider=last.provider,
        model=last.model,
        repair_attempted=any(part.repair_attempted for part in parts),
    )


class AnalysisService:
    def __init__(
        self,
        *,
        driver: LLMDriver,
        rejections: "RejectionService | None" = None,
    ) -> None:
        self._driver = driver
        self._last_error: LLMError | None = None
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

    async def analyze(
        self, session: Session, *, open_items: Sequence[str] = ()
    ) -> ConversationAnalysis:
        """Analyse a conversation, in windows when it is long.

        `open_items` are the user's open commitments from earlier
        conversations that this transcript seems to touch. They are shown to
        the model so that "push it to Monday" can name the task it changes
        (`supersedes`) instead of becoming a second copy of it.
        """
        transcript = (session.transcript or "").strip()
        if len(transcript) < MIN_TRANSCRIPT_CHARS:
            return ConversationAnalysis(
                id=session.id,
                session_id=session.id,
                degraded=True,
                degraded_reason="Transcript too short to analyse",
                provider=self._driver.name,
            )

        open_block = (
            OPEN_ITEMS_BLOCK.format(
                items="\n".join(f"- {item}" for item in open_items)
            )
            if open_items
            else ""
        )
        windows = split_windows(transcript)
        if len(windows) == 1:
            return await self._analyze_part(session, transcript, open_block)

        # A long conversation: one call per window, each told how the
        # previous one ended and what was already noted, so a reference
        # back ("that report") still resolves and nothing is noted twice.
        parts: list[ConversationAnalysis] = []
        self._last_error = None
        for index, window in enumerate(windows):
            context = open_block
            if parts:
                noted = [item.title for part in parts for item in part.items]
                context += EARLIER_BLOCK.format(
                    tail=tail(windows[index - 1]),
                    noted="\n".join(f"- {title}" for title in noted) or "- (nothing yet)",
                )
            parts.append(await self._window(session, window, context, index))
        if all(part.degraded for part in parts) and self._last_error is not None:
            # Nothing could be read: fail the job so it is tried again
            # later, rather than storing an empty analysis as the result.
            raise self._last_error
        merged = merge_parts(session, parts)
        log_event(
            logger,
            "analysis.windowed",
            session_id=session.id,
            windows=len(windows),
            items=len(merged.items),
            degraded_windows=sum(1 for part in parts if part.degraded),
        )
        return merged

    async def _window(
        self, session: Session, window: str, context: str, index: int
    ) -> ConversationAnalysis:
        """One window of a long recording. A model that is busy or slow for
        one window costs that window, not the whole recording: it is tried
        once more after a pause, then recorded as a gap that the merged
        analysis names."""
        for attempt in (1, 2):
            try:
                return await self._analyze_part(session, window, context)
            except LLMError as exc:
                self._last_error = exc
                log_event(
                    logger,
                    "analysis.window_failed",
                    session_id=session.id,
                    window=index,
                    attempt=attempt,
                    reason=str(exc)[:200],
                )
                if attempt == 1:
                    await asyncio.sleep(WINDOW_RETRY_S)
        return ConversationAnalysis(
            id=session.id,
            session_id=session.id,
            degraded=True,
            degraded_reason=str(self._last_error)[:300],
            provider=self._driver.name,
        )

    async def _analyze_part(
        self, session: Session, transcript: str, context: str
    ) -> ConversationAnalysis:
        """One model call over one transcript (or one window of it)."""
        anchor = session_now(session.started_at, session.tz)
        user_prompt = USER_TEMPLATE.format(
            recorded_on=anchor.date().isoformat(),
            weekday=anchor.strftime("%A"),
            tz=session.tz,
            transcript=transcript,
            rejected=await self._rejected_block(session.user_id),
            context=context,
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

    @staticmethod
    def _notes(raw: RawAnalysis, transcript: str) -> list[Note]:
        """Notes as the model wrote them, each quote held to the transcript.

        A note's points paraphrase, like the summary does. Its quote is the
        one thing offered as the user's own words, so a quote that cannot be
        found is removed rather than shown.
        """
        notes: list[Note] = []
        for note in raw.notes:
            heading = note.heading.strip()
            points = [p.strip() for p in note.points if p and p.strip()]
            if not heading or not points:
                continue
            quote = note.quote.strip()
            if quote and not verify_quote(quote, transcript):
                quote = ""
            notes.append(Note(heading=heading, points=points[:8], quote=quote))
        return notes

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

            if is_example(candidate.source_quote, transcript):
                dropped.append(
                    DroppedItem(
                        title=candidate.title,
                        reason="example: said to show what could be said",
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
            if resolved.time and resolved.resolution is DateResolution.AMBIGUOUS:
                # "शाम को 6 बजे" is often copied as "6 बजे". The quote still
                # says which half of the day it was.
                part = part_of_day(candidate.source_quote)
                if part and part_of_day(candidate.due_raw or "") is None:
                    fuller = resolve_due(f"{part} {candidate.due_raw}", anchor)
                    if fuller.time:
                        resolved = fuller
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

        items, folded = fold_alarms(items)
        dropped += [
            DroppedItem(
                title=item.title,
                reason="duplicate of an earlier item",
                source_quote=item.source_quote,
            )
            for item in folded
        ]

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
            kind=raw.kind,
            notes=self._notes(raw, transcript),
            dropped=dropped,
            provider=provider,
            model=model,
            repair_attempted=repaired,
        )
