"""Consolidation: turning conversations into experiences, verified.

One pass per new conversation, in the order they happened. Each pass shows
the model:

- the new conversation, every line labelled (`L1`, `L2`, ...);
- the earlier conversations most similar to it, found by retrieval - where a
  decision whose outcome this is would be, weeks back and in other words;
- the experiences already written that cite those, so an outcome *updates*
  its decision instead of starting a duplicate;
- the person's recent rejections, so the same wrong reading is not proposed
  twice (Omi's bounded negative feedback: newest eight).

Consolidating per conversation instead of the whole life in one prompt is
measured, not assumed: one whole-corpus pass missed two of the bench's seven
lessons. Retrieval is what lets a small window see far back.

## What verification does, deterministically, after the model answers

- Line labels that were not shown are dropped; a record left with no decision
  line is rejected.
- Evidence text is copied from the utterance index. The model never writes it.
- An outcome cited from a line said *before* the decision is dropped: an
  outcome cannot precede what it is an outcome of.
- A lesson marked as said must cite the line, and becomes that line verbatim.
  An inferred lesson needs a cited outcome to rest on.
- Any figure in the model's prose that does not appear in the lines it cites
  replaces that prose with the lines themselves ("Rs 7.99" never survives).
- A new record whose decision lines another experience already holds is an
  update to that one, not a second copy.
"""

from __future__ import annotations

import asyncio
import json
import re
from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel, Field
from pydantic import ValidationError as PydanticValidationError

from app.core.errors import LLMError
from app.core.logging import get_logger, log_event
from app.core.text import extract_json_object
from app.core.time_utils import utc_now
from app.models.analysis import ConversationAnalysis
from app.models.ask import SourceKind
from app.models.domain import Session
from app.models.experiences import (
    ConsolidationReport,
    ConsolidationState,
    Evidence,
    Experience,
    ExperienceStatus,
)
from app.models.memory import MemoryBasis
from app.models.utterances import Utterance
from app.repositories.base import Repository
from app.services.llm.base import LLMDriver

logger = get_logger(__name__)

#: Earlier conversations shown beside the new one.
RELATED = 4
#: A related conversation longer than this is shown by its best-matching
#: lines and their neighbours, not whole.
WHOLE_UP_TO = 24
#: Existing experiences shown per pass: those citing the conversations in
#: view, then ones with a lesson (what a new decision might apply), then
#: other open ones.
EXISTING_SHOWN = 16
#: Recent rejections fed back, newest first.
REJECTIONS_SHOWN = 8
#: Waits before retrying a rate-limited or failed call, in seconds. Groq's
#: free tier allows 8,000 tokens a minute and a pass is ~2,000, so the first
#: bench run was mostly 429s; these let a minute's budget refill.
RETRY_WAITS = (15.0, 30.0, 60.0)

SYSTEM = """You maintain a person's EXPERIENCES from their recorded conversations.

An experience is a decision or action the person took, what came of it, and
what they concluded. It is what lets an assistant later say "last time you
did X, Y happened".

Only decisions with stakes: a choice between options, a risk taken, a way of
working adopted, a bet whose result they would learn from - a supplier, a
hire, a price, a payment term, how hard to work. NOT errands and to-dos
("send the deck tonight", "book tickets", "come home for Diwali"): those are
tasks, tracked elsewhere. Small talk and pure updates are not experiences.

You are shown a NEW conversation and some EARLIER ones, each line labelled
like L12. You are also shown EXISTING experiences (x1, x2, ...).

Return experiences that the NEW conversation creates or changes:
- a decision made in it (status open, no outcome yet), or
- an outcome or lesson in it for a decision in an earlier conversation or an
  existing experience: return that experience with its `existing` id and the
  new lines added. Attach it to the ORIGINAL decision the outcome is about
  (choosing the supplier, hiring the person), not to a later follow-up step
  in the same story. Prefer updating an existing experience to creating a
  near-duplicate of it.
- a decision that follows the lesson of an existing experience ("no agency
  this time", "trial first") must list that experience in `applies`.

Rules:
- Cite lines only by their labels. Never quote text yourself.
- decision_lines: where the decision was made. Required.
- outcome_lines: where what happened is said. Only what was actually said.
- lesson_said true only if the person themselves stated the conclusion, and
  then lesson_lines must cite where.
- If they never stated it, you may give a lesson that the cited outcome
  directly supports, with lesson_said false.
- Numbers: copy them exactly as spoken in the lines; never convert units.
- applies: ids of existing experiences whose lesson this decision follows.
- Return {"experiences": []} if nothing qualifies. That is common.

JSON only:
{"experiences": [{"existing": "x1" or null, "situation": str,
"decision": str, "decision_lines": [str], "outcome": str,
"outcome_lines": [str], "lesson": str, "lesson_said": bool,
"lesson_lines": [str], "applies": [str]}]}"""


class _Proposal(BaseModel):
    existing: str | None = None
    situation: str = ""
    decision: str = ""
    decision_lines: list[str] = Field(default_factory=list)
    outcome: str = ""
    outcome_lines: list[str] = Field(default_factory=list)
    lesson: str = ""
    lesson_said: bool = False
    lesson_lines: list[str] = Field(default_factory=list)
    applies: list[str] = Field(default_factory=list)


class _Proposals(BaseModel):
    experiences: list[_Proposal] = Field(default_factory=list)


_NUMBER = re.compile(r"\d+(?:[.,]\d+)*")


def _figures(text: str) -> set[str]:
    return {m.group().replace(",", "") for m in _NUMBER.finditer(text)}


def numbers_check(prose: str, evidence: Sequence[Evidence]) -> bool:
    """Every figure in `prose` appears among the cited lines' figures."""
    wanted = _figures(prose)
    if not wanted:
        return True
    have: set[str] = set()
    for item in evidence:
        have |= _figures(item.text)
    return wanted <= have


def _verbatim(evidence: Sequence[Evidence]) -> str:
    return " ".join(f'"{e.text}"' for e in evidence)


class ExperienceService:
    def __init__(
        self,
        *,
        experiences: Repository[Experience],
        state: Repository[ConsolidationState],
        sessions: Repository[Session],
        analyses: Repository[ConversationAnalysis],
        utterances: Repository[Utterance],
        llm: LLMDriver,
        retrieval: Any = None,
    ) -> None:
        self._experiences = experiences
        self._state = state
        self._sessions = sessions
        self._analyses = analyses
        self._utterances = utterances
        self._llm = llm
        self._retrieval = retrieval

    # --- reading -------------------------------------------------------------

    async def list(self, user_id: str, *, include_retired: bool = False) -> list[Experience]:
        rows = await self._experiences.list(user_id=user_id)
        if not include_retired:
            rows = [r for r in rows if not r.is_retired]
        return sorted(rows, key=lambda r: r.decided_at or r.created_at, reverse=True)

    async def get(self, experience_id: str, *, user_id: str) -> Experience | None:
        row = await self._experiences.get(experience_id)
        return row if row is not None and row.user_id == user_id else None

    # --- the user's verdict ----------------------------------------------------

    async def confirm(self, experience_id: str, *, user_id: str) -> Experience | None:
        row = await self.get(experience_id, user_id=user_id)
        if row is None:
            return None
        row.basis = MemoryBasis.DECIDED
        row.retired_reason = None
        row.touch()
        return await self._experiences.put(row)

    async def reject(
        self, experience_id: str, *, user_id: str, reason: str = "rejected by user"
    ) -> Experience | None:
        """Retire, never delete: the rejection teaches the next pass."""
        row = await self.get(experience_id, user_id=user_id)
        if row is None:
            return None
        row.retired_reason = reason or "rejected by user"
        row.touch()
        return await self._experiences.put(row)

    async def forget_session(self, session_id: str) -> int:
        """A deleted conversation's lines leave every experience citing them.

        An experience left with no decision line has lost what it rests on,
        and goes too. Returns how many experiences were deleted.
        """
        deleted = 0
        for row in await self._experiences.list():
            if session_id not in row.source_session_ids:
                continue
            row.decision_evidence = [e for e in row.decision_evidence if e.session_id != session_id]
            row.outcome_evidence = [e for e in row.outcome_evidence if e.session_id != session_id]
            row.lesson_evidence = [e for e in row.lesson_evidence if e.session_id != session_id]
            if not row.decision_evidence:
                await self._experiences.delete(row.id)
                deleted += 1
                continue
            if not row.outcome_evidence:
                row.outcome, row.status = "", ExperienceStatus.OPEN
            if row.lesson_said and not row.lesson_evidence:
                row.lesson, row.lesson_said = "", False
            row.touch()
            await self._experiences.put(row)
        state_rows = await self._state.list()
        for state in state_rows:
            if session_id in state.processed:
                state.processed.remove(session_id)
                await self._state.put(state)
        return deleted

    # --- consolidation -------------------------------------------------------

    async def consolidate(
        self, user_id: str, *, limit: int | None = None
    ) -> ConsolidationReport:
        """Read every analysed conversation not read before, oldest first."""
        report = ConsolidationReport()
        state = await self._state.get(user_id) or ConsolidationState(id=user_id)
        done = set(state.processed)
        analysed = {a.session_id for a in await self._analyses.list()}
        pending = sorted(
            (
                s
                for s in await self._sessions.list(user_id=user_id)
                if s.id in analysed and s.id not in done
            ),
            key=lambda s: s.started_at,
        )
        for session in pending[:limit]:
            try:
                await self._with_retries(user_id, session, report)
            except LLMError as exc:
                # Stop, do not skip ahead. Order matters: an outcome read
                # before its decision exists has nothing to attach to. The
                # rest are unread and the next run starts here.
                report.errors.append(f"{session.id}: stopped: {exc}"[:300])
                log_event(
                    logger, "experiences.run_stopped",
                    session_id=session.id, error=str(exc)[:200],
                )
                break
            except Exception as exc:  # noqa: BLE001 - this conversation only
                # Not the provider: this conversation's answer was unusable.
                # Marked read so it cannot block every later night.
                report.errors.append(f"{session.id}: {type(exc).__name__}: {exc}"[:300])
                log_event(
                    logger, "experiences.pass_failed",
                    session_id=session.id, error=str(exc)[:200],
                )
            state.processed.append(session.id)
            report.conversations_read += 1
            state.last_run_at = utc_now()
            await self._state.put(state)
        log_event(
            logger, "experiences.consolidated",
            **report.model_dump(exclude={"errors"}), errors=len(report.errors),
        )
        return report

    async def _with_retries(
        self, user_id: str, session: Session, report: ConsolidationReport
    ) -> None:
        for wait in (*RETRY_WAITS, None):
            try:
                await self._consolidate_one(user_id, session, report)
                return
            except LLMError as exc:
                if not exc.retryable or wait is None:
                    raise
                await asyncio.sleep(wait)

    async def _lines(self, session_id: str) -> list[Utterance]:
        rows = await self._utterances.list(session_id=session_id)
        return sorted(rows, key=lambda u: u.seq)

    async def _related(self, user_id: str, session: Session, lines: list[Utterance]) -> list[tuple[Session, list[Utterance]]]:
        """Earlier conversations most like this one, with the lines to show."""
        if self._retrieval is None or not lines:
            return []
        query = " ".join(u.text for u in lines)[:1500]
        result = await self._retrieval.retrieve(query, user_id=user_id, limit=20)
        out: list[tuple[Session, list[Utterance]]] = []
        for item in result.items:
            if item.kind is not SourceKind.CONVERSATION or item.id == session.id:
                continue
            other = await self._sessions.get(item.id)
            if other is None or other.started_at >= session.started_at:
                continue
            other_lines = await self._lines(other.id)
            if len(other_lines) > WHOLE_UP_TO:
                wanted = set(item.quotes)
                keep: set[int] = set()
                for index, u in enumerate(other_lines):
                    if u.text in wanted:
                        keep |= {index - 1, index, index + 1}
                keep |= set(range(min(4, len(other_lines))))
                other_lines = [u for i, u in enumerate(other_lines) if i in keep]
            out.append((other, other_lines))
            if len(out) >= RELATED:
                break
        return sorted(out, key=lambda pair: pair[0].started_at)

    async def _consolidate_one(
        self, user_id: str, session: Session, report: ConsolidationReport
    ) -> None:
        lines = await self._lines(session.id)
        if not lines:
            return
        related = await self._related(user_id, session, lines)

        labels: dict[str, tuple[Utterance, Session]] = {}
        blocks: list[str] = []
        titles = {a.session_id: a.title for a in await self._analyses.list()}

        def block(header: str, s: Session, rows: list[Utterance]) -> str:
            out = [f"{header} {s.started_at:%Y-%m-%d} | {titles.get(s.id) or 'conversation'}"]
            for u in rows:
                label = f"L{len(labels) + 1}"
                labels[label] = (u, s)
                out.append(f"{label}: {u.text}")
            return "\n".join(out)

        for other, rows in related:
            blocks.append(block("EARLIER", other, rows))
        blocks.append(block("NEW", session, lines))

        # Related first: the record an outcome belongs to is the one citing
        # the conversations retrieval found. Measured: when open records
        # were simply newest-first, recent to-dos pushed the older decision
        # out of the window and its outcome started a duplicate.
        related_ids = {s.id for s, _ in related} | {session.id}
        live = await self.list(user_id)
        cited = [r for r in live if set(r.source_session_ids) & related_ids]
        resolved_lessons = [
            r for r in live if r not in cited and r.lesson and r.status is ExperienceStatus.RESOLVED
        ]
        still_open = [
            r for r in live
            if r not in cited and r not in resolved_lessons and r.status is ExperienceStatus.OPEN
        ]
        existing_rows = (cited + resolved_lessons + still_open)[:EXISTING_SHOWN]
        existing = {f"x{i + 1}": r for i, r in enumerate(existing_rows)}
        rejected = [
            r for r in await self._experiences.list(user_id=user_id) if r.is_retired
        ]
        rejected.sort(key=lambda r: r.updated_at, reverse=True)

        user = "\n\n".join(blocks)
        if existing:
            user += "\n\nEXISTING\n" + "\n".join(
                f"{key}: decision: {r.decision} | outcome: {r.outcome or '(not yet)'}"
                f" | lesson: {r.lesson or '(none)'}"
                for key, r in existing.items()
            )
        if rejected:
            user += "\n\nREJECTED BY THE PERSON - do not propose these again\n" + "\n".join(
                f"- {r.decision} ({r.retired_reason})"
                for r in rejected[:REJECTIONS_SHOWN]
            )

        response = await self._llm.complete_json(system=SYSTEM, user=user)
        try:
            proposals = _Proposals.model_validate(
                json.loads(extract_json_object(response.text or ""))
            )
        except (json.JSONDecodeError, PydanticValidationError) as exc:
            report.rejected["unparseable"] = report.rejected.get("unparseable", 0) + 1
            raise ValueError(f"unparseable consolidation: {exc}") from exc

        for proposal in proposals.experiences:
            await self._apply(user_id, proposal, labels, existing, report)

    async def _apply(
        self,
        user_id: str,
        proposal: _Proposal,
        labels: dict[str, tuple[Utterance, Session]],
        existing: dict[str, Experience],
        report: ConsolidationReport,
    ) -> None:
        def reject(reason: str) -> None:
            report.rejected[reason] = report.rejected.get(reason, 0) + 1

        def cite(refs: Sequence[str]) -> list[Evidence]:
            out: list[Evidence] = []
            for ref in dict.fromkeys(r.strip() for r in refs):
                if ref in labels:
                    u, _ = labels[ref]
                    out.append(Evidence(
                        session_id=u.session_id, utterance_id=u.id,
                        text=u.text, said_at=u.started_at,
                    ))
            return out

        target = existing.get(proposal.existing or "")
        decision_ev = cite(proposal.decision_lines)
        if target is None and not decision_ev:
            reject("no decision line")
            return
        outcome_ev = cite(proposal.outcome_lines)
        lesson_ev = cite(proposal.lesson_lines)

        # A new record whose decision another experience already holds is an
        # update to that one.
        if target is None:
            held = {e.utterance_id for e in decision_ev}
            for row in await self._experiences.list(user_id=user_id):
                if not row.is_retired and held & {e.utterance_id for e in row.decision_evidence}:
                    target = row
                    break

        row = target or Experience(user_id=user_id, decision=proposal.decision.strip())
        created = target is None
        if created:
            row.situation = proposal.situation.strip()
            row.decision_evidence = decision_ev
        else:
            known = {e.utterance_id for e in row.decision_evidence}
            row.decision_evidence += [e for e in decision_ev if e.utterance_id not in known]

        decided_at = row.decided_at
        if decided_at is not None:
            early = [e for e in outcome_ev if e.said_at < decided_at]
            if early:
                reject("outcome before decision")
                outcome_ev = [e for e in outcome_ev if e.said_at >= decided_at]

        # Prose that carries a figure its lines do not becomes the lines.
        if created and not numbers_check(row.decision, decision_ev):
            row.decision = _verbatim(decision_ev)
            row.flags.append("decision: figure not in cited lines, replaced by them")
            report.numbers_corrected += 1
        if created and not numbers_check(row.situation, [*decision_ev, *outcome_ev]):
            row.situation = ""
            row.flags.append("situation: figure not in cited lines, dropped")
            report.numbers_corrected += 1

        if outcome_ev:
            known = {e.utterance_id for e in row.outcome_evidence}
            row.outcome_evidence += [e for e in outcome_ev if e.utterance_id not in known]
            outcome = proposal.outcome.strip()
            if not numbers_check(outcome, row.outcome_evidence):
                outcome = _verbatim(outcome_ev)
                row.flags.append("outcome: figure not in cited lines, replaced by them")
                report.numbers_corrected += 1
            row.outcome = outcome or _verbatim(outcome_ev)
            row.status = ExperienceStatus.RESOLVED

        if proposal.lesson_said:
            if lesson_ev:
                row.lesson_evidence = lesson_ev
                row.lesson = " ".join(e.text for e in lesson_ev)
                row.lesson_said = True
            else:
                reject("said lesson without its line")
        elif proposal.lesson.strip() and not row.lesson_said:
            if row.outcome_evidence and numbers_check(proposal.lesson, row.evidence):
                row.lesson = proposal.lesson.strip()
            else:
                reject("inferred lesson without an outcome")

        ids = {key: r.id for key, r in existing.items()}
        for ref in proposal.applies:
            earlier = existing.get(ref)
            if (
                earlier is not None
                and earlier.id != row.id
                and earlier.decided_at is not None
                and row.decided_at is not None
                and earlier.decided_at < row.decided_at
                and ids[ref] not in row.applies
            ):
                row.applies.append(ids[ref])

        row.touch()
        await self._experiences.put(row)
        if created:
            report.created += 1
        else:
            report.updated += 1
