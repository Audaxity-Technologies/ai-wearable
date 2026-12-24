"""Persistent memory: entity resolution, dedup, conflicts, retrieval.

## What gets remembered

Selectivity is the whole game. A system that remembers everything is a
transcript archive; a system that remembers the right things is an assistant.
Three categories are stored, and nothing else:

1. **People** who took part in or were named in a conversation.
2. **Projects** that were discussed.
3. **Durable facts** - decisions, commitments, assignments and requirements.

Deliberately NOT stored: suggestions ("maybe we should..."), open questions,
and general discussion. A floated idea is not a fact about the world, and
promoting one to memory is how an assistant starts confidently telling you
things you never agreed to.

## Admission

Three gates, each refusing a different wrong fact, and each counted on the
write result rather than logged as text (`MemoryWriteResult`):

1. **Basis.** `MemoryBasis` splits what we store into *decided* and
   *observed*, and refuses *proposed* outright. The line matters downstream:
   an observed statement may not close a decided one, so "we need the deck by
   Friday" no longer overturns "we decided the deck ships Tuesday".
2. **Owner evidence.** An owner is asserted only when something supports it.
   `services/attribution.py` already resolves this for tasks; memory used the
   model's raw answer, so the same sentence became an open question on the
   task and a stated fact in memory. An unresolvable "I will" is now recorded
   as `unknown` — demoted, never rewritten as somebody else's commitment.
3. **Quote.** Unchanged, and enforced upstream in `services/analysis.py`: an
   item whose quote is not in the transcript never reaches here.

## What happens on a re-mention

The same project discussed on Monday and Wednesday is one memory with two
source sessions, a higher confidence and a bumped `last_seen` - not two rows.

## What happens on a contradiction

Nothing is overwritten. If Monday's "ship by Friday" becomes Wednesday's "ship
by next Tuesday", both rows survive and reference each other through
`conflicts_with`. The app shows both and lets the user resolve it. Silently
replacing the old value destroys the one thing that makes the contradiction
worth surfacing.
"""

from __future__ import annotations

from collections.abc import Sequence
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from app.core.errors import NotFoundError, ValidationError
from app.core.logging import get_logger, log_event
from app.core.text import normalise, quote_similarity
from app.core.time_utils import utc_now
from app.models.analysis import (
    ACTIONABLE_ACTS,
    ConversationAnalysis,
    DateResolution,
    SpeechAct,
)
from app.models.domain import Session
from app.models.analysis import AnalysisItem, OWNER_GROUP, OWNER_UNKNOWN
from app.core.lineage import resolve_root, resolve_root_in
from app.models.memory import (
    ADJUDICATION_DAYS,
    AdjudicationResult,
    Memory,
    MemoryBasis,
    MemoryLayer,
    MemoryCandidate,
    MemoryHit,
    MemoryKind,
    MemoryWriteResult,
)
from app.services.attribution import OwnerEvidence, resolve_owner
from app.repositories.base import Repository

if TYPE_CHECKING:  # pragma: no cover - import cycle: rejections needs Memory
    from app.services.graph import GraphService
    from app.services.rejections import RejectionService

logger = get_logger(__name__)

#: Acts durable enough to remember as facts. Suggestions, questions and
#: general discussion are deliberately excluded.
DURABLE_ACTS = frozenset(ACTIONABLE_ACTS | {SpeechAct.DECISION})

#: How settled each kind of statement is.
#:
#: A commitment and a decision were settled by someone who was there. An
#: assignment and a requirement were not: "you should send it" and "we need
#: it sent" both describe work nobody present has taken on, which is exactly
#: the distinction the open-loops ledger rests on. Everything else is
#: floated, and floated statements are not admitted.
BASIS_BY_ACT = {
    SpeechAct.COMMITMENT: MemoryBasis.DECIDED,
    SpeechAct.DECISION: MemoryBasis.DECIDED,
    SpeechAct.ASSIGNMENT: MemoryBasis.OBSERVED,
    SpeechAct.REQUIREMENT: MemoryBasis.OBSERVED,
    SpeechAct.SUGGESTION: MemoryBasis.PROPOSED,
    SpeechAct.QUESTION: MemoryBasis.PROPOSED,
    SpeechAct.DISCUSSION: MemoryBasis.PROPOSED,
}

#: Why a memory was retired. One of these goes on every archived row, so
#: "why is this not current" is answerable from the row itself rather than by
#: inferring it from which other fields happen to be set.
RETIRED_SUPERSEDED = "superseded"
RETIRED_CORRECTED = "corrected"
RETIRED_RESOLVED = "resolved_against"

#: Why a memory was promoted to long-term. Promotion is deterministic and
#: made in code; these are the only four rules, in the order they are tried.
PROMOTED_USER_CONFIRMED = "user_confirmed"
PROMOTED_CORRECTED = "user_corrected"
PROMOTED_CORROBORATED = "corroborated"
PROMOTED_DECIDED = "decided_and_dated"

#: How many distinct conversations corroborate a fact. Two: one conversation
#: is an assertion, two independent ones are a pattern. This is the number
#: `mention_count` was always implying without anything acting on it.
CORROBORATING_SESSIONS = 2

#: Owner evidence that is not good enough to assert an owner. The model said
#: "whoever was speaking" and more than one person could have been.
UNTRUSTED_OWNER_EVIDENCE = frozenset({OwnerEvidence.UNRESOLVED_SPEAKER})

#: Items below this confidence are not worth remembering.
MIN_FACT_CONFIDENCE = 0.4

#: Name similarity above which two entities are treated as the same ("Manan"
#: vs "Manan Dudeja"). Below it they stay separate.
ENTITY_MATCH_THRESHOLD = 0.85

#: How closely a `supersedes` hint must match an existing fact before the two
#: are linked as a conflict. Lower than entity matching because the hint is a
#: paraphrase, not a name; still high enough to avoid false conflicts.
SUPERSEDES_MATCH_THRESHOLD = 0.5

#: Words ignored when scoring a search query.
STOPWORDS = frozenset(
    {
        "a", "an", "the", "is", "are", "was", "were", "be", "been", "being",
        "to", "of", "in", "on", "at", "for", "with", "about", "and", "or",
        "what", "when", "who", "did", "do", "does", "i", "we", "you", "my",
        "our", "it", "that", "this", "any", "all", "have", "has", "had",
    }
)


class MemoryService:
    def __init__(
        self,
        *,
        memories: Repository[Memory],
        rejections: "RejectionService | None" = None,
        graph: "GraphService | None" = None,
    ) -> None:
        # Optional so a test can exercise memory on its own; when it is
        # absent a deletion is simply suppression, as it was before.
        self._rejections = rejections
        self._memories = memories
        # Also optional, and for the same reason. Absent, no graph is kept
        # and `GraphService.rebuild` can construct it from the ledger later.
        self._graph = graph

    # --- writing ----------------------------------------------------------

    async def reattribute(
        self, session: Session, analysis: ConversationAnalysis
    ) -> int:
        """Bring facts this conversation wrote into line with a correction.

        Only facts that rest on this conversation alone and that nobody has
        corrected: a fact other conversations support is not this one's to
        rewrite.
        """
        result = MemoryWriteResult()
        fresh = {
            c.key: c
            for c in self._candidates(analysis, session, result)
            if c.kind is MemoryKind.FACT
        }
        changed: list[Memory] = []
        for memory in await self._memories.list(user_id=session.user_id):
            candidate = fresh.get(memory.key)
            if (
                candidate is None
                or memory.source_session_ids != [session.id]
                or memory.corrected_at is not None
                or memory.content == candidate.content
            ):
                continue
            memory.content = candidate.content
            memory.subject = candidate.subject
            memory.owner_evidence = candidate.owner_evidence
            memory.attributes = dict(candidate.attributes)
            memory.touch()
            await self._memories.put(memory)
            changed.append(memory)
        if changed and self._graph is not None:
            try:
                await self._graph.rebuild(session.user_id)
            except Exception:  # pragma: no cover - a projection
                logger.exception("graph.record_failed")
        return len(changed)

    async def write_from_analysis(
        self, session: Session, analysis: ConversationAnalysis
    ) -> MemoryWriteResult:
        result = MemoryWriteResult()
        if analysis.degraded:
            # Nothing trustworthy to remember.
            return result

        existing = await self._memories.list(user_id=session.user_id)
        for candidate in self._candidates(analysis, session, result):
            await self._apply(
                candidate,
                session=session,
                existing=existing,
                result=result,
            )

        # Derived here, from the rows just written, and never by a later
        # enrichment pass - Omi's rule, and the half of their atomicity
        # claim we can actually honour. See `services/graph.py` on why a
        # torn write is survivable: the graph is a projection.
        if self._graph is not None:
            touched = [
                row
                for row in await self._memories.list(user_id=session.user_id)
                if row.id in set(result.created) | set(result.updated)
            ]
            try:
                await self._graph.record_for(session.user_id, touched)
            except Exception:  # pragma: no cover - a projection is not worth
                # losing a memory over. `rebuild` repairs it.
                logger.exception("graph.record_failed")

        log_event(
            logger,
            "memory.written",
            session_id=session.id,
            created=len(result.created),
            updated=len(result.updated),
            conflicted=len(result.conflicted),
            skipped=result.skipped,
            dropped_proposed=result.dropped_proposed,
            demoted_owner_untrusted=result.demoted_owner_untrusted,
            refused_to_close_decided=result.refused_to_close_decided,
        )
        return result

    def _candidates(
        self,
        analysis: ConversationAnalysis,
        session: Session,
        result: MemoryWriteResult,
    ) -> list[MemoryCandidate]:
        candidates: list[MemoryCandidate] = []

        for person in analysis.participants:
            if not person.name.strip():
                continue
            candidates.append(
                MemoryCandidate(
                    kind=MemoryKind.PERSON,
                    key=f"person:{normalise(person.name)}",
                    name=person.name.strip(),
                    content=(
                        f"{person.name.strip()} took part in a conversation."
                        if person.speaking
                        else f"{person.name.strip()} was mentioned in a "
                        "conversation."
                    ),
                    attributes={"speaking": str(person.speaking).lower()},
                    # Who took part is something we saw, not something anyone
                    # decided.
                    basis=MemoryBasis.OBSERVED,
                    subject=person.name.strip(),
                    confidence=0.7 if person.speaking else 0.5,
                )
            )

        for project in analysis.projects:
            if not project.strip():
                continue
            candidates.append(
                MemoryCandidate(
                    kind=MemoryKind.PROJECT,
                    key=f"project:{normalise(project)}",
                    name=project.strip(),
                    content=f"{project.strip()} is an active project.",
                    basis=MemoryBasis.OBSERVED,
                    subject=project.strip(),
                    confidence=0.7,
                )
            )

        for item in analysis.items:
            basis = BASIS_BY_ACT.get(item.act, MemoryBasis.PROPOSED)
            if basis is MemoryBasis.PROPOSED:
                # Floated, not settled. Counted so a prompt regression that
                # starts classifying commitments as suggestions is visible.
                result.dropped_proposed += 1
                continue
            if item.confidence < MIN_FACT_CONFIDENCE:
                result.skipped += 1
                continue
            candidates.append(
                self._fact_candidate(
                    item, analysis, session, basis=basis, result=result
                )
            )

        return candidates

    @staticmethod
    def _fact_candidate(
        item: AnalysisItem,
        analysis: ConversationAnalysis,
        session: Session,
        *,
        basis: MemoryBasis,
        result: MemoryWriteResult,
    ) -> MemoryCandidate:
        project = (item.project or "").strip()

        # The same resolution tasks use, for the same reason. Without it the
        # model's "whoever was speaking" became a named owner in memory while
        # the task for the identical sentence stayed an open question.
        owner, evidence, _candidates = resolve_owner(item, analysis, session)
        if evidence in UNTRUSTED_OWNER_EVIDENCE:
            # Demote, never rewrite. Attributing it to the other person in the
            # room would be inventing an obligation, which is the one error
            # this codebase refuses everywhere.
            owner = OWNER_UNKNOWN
            result.demoted_owner_untrusted += 1

        attributes = {
            "act": item.act.value,
            "owner": owner,
            "owner_evidence": evidence.value,
        }
        if project:
            attributes["project"] = project
        if item.due.date:
            attributes["due_date"] = item.due.date.isoformat()
        if item.due.raw:
            attributes["due_raw"] = item.due.raw
        attributes["due_resolution"] = item.due.resolution.value

        if item.act is SpeechAct.COMMITMENT:
            content = f"{owner} committed to: {item.title}"
        elif item.act is SpeechAct.ASSIGNMENT:
            content = f"{item.title} — assigned to {owner}"
        elif item.act is SpeechAct.DECISION:
            content = f"Decided: {item.title}"
        else:
            content = f"Needs doing: {item.title}"

        if item.due.date:
            content += f" (due {item.due.date.isoformat()})"
        elif item.due.resolution is DateResolution.AMBIGUOUS and item.due.raw:
            content += f" (due {item.due.raw} — needs clarification)"

        return MemoryCandidate(
            kind=MemoryKind.FACT,
            key=f"fact:{normalise(project)}:{normalise(item.title)}",
            name=item.title,
            content=content,
            basis=basis,
            # What the work is about. The project when there is one, else the
            # person it belongs to, else the work itself - which our facts
            # always name, because they are items of work rather than
            # attributes of a person. Omi drops a subject-less memory; for us
            # there is no such thing, and dropping an unowned requirement
            # would empty the open-loops ledger's unattributed bucket.
            subject=project or (
                owner if owner not in (OWNER_UNKNOWN, OWNER_GROUP) else item.title
            ),
            owner_evidence=evidence.value,
            attributes=attributes,
            source_quote=item.source_quote,
            confidence=item.confidence,
            supersedes=item.supersedes,
        )

    async def _apply(
        self,
        candidate: MemoryCandidate,
        *,
        session: Session,
        existing: list[Memory],
        result: MemoryWriteResult,
    ) -> None:
        match = self._resolve(candidate, existing)

        if match is None:
            # A change is usually worded differently from the thing it
            # changes ("investor pitch deadline moved" vs "investor pitch
            # ready by Friday"), so the key never matches. The extractor's
            # `supersedes` hint is what links them.
            superseded = self._find_superseded(candidate, existing)
            if superseded is not None and not self._may_close(
                candidate, superseded
            ):
                result.refused_to_close_decided += 1
                log_event(
                    logger,
                    "memory.refused_to_close",
                    session_id=session.id,
                    existing_id=superseded.id,
                    existing_basis=superseded.basis.value,
                    candidate_basis=candidate.basis.value,
                )
                superseded = None
            memory = self._create(candidate, session)

            if superseded is not None:
                memory.conflicts_with = [superseded.id]
                await self._memories.put(memory)
                superseded.conflicts_with = sorted(
                    {*superseded.conflicts_with, memory.id}
                )
                self._invalidate(superseded, memory)
                superseded.touch()
                await self._memories.put(superseded)
                existing.append(memory)
                result.conflicted.append(memory.id)
                log_event(
                    logger,
                    "memory.superseded",
                    session_id=session.id,
                    existing_id=superseded.id,
                    new_id=memory.id,
                    hint=candidate.supersedes,
                )
                return

            await self._memories.put(memory)
            existing.append(memory)
            result.created.append(memory.id)
            return

        if (
            candidate.kind is MemoryKind.FACT
            and self._contradicts(match, candidate)
            and not self._may_close(candidate, match)
        ):
            # Same fact, different date, but a restated need does not overturn
            # a decision. Merge it instead: the quote is kept, the mention
            # counts, and the decided row stays current.
            result.refused_to_close_decided += 1
            log_event(
                logger,
                "memory.refused_to_close",
                session_id=session.id,
                existing_id=match.id,
                existing_basis=match.basis.value,
                candidate_basis=candidate.basis.value,
            )
            self._merge(match, candidate, session)
            await self._memories.put(match)
            result.updated.append(match.id)
            return

        if candidate.kind is MemoryKind.FACT and self._contradicts(
            match, candidate
        ):
            conflict = self._create(candidate, session)
            conflict.conflicts_with = [match.id]
            await self._memories.put(conflict)

            match.conflicts_with = sorted({*match.conflicts_with, conflict.id})
            self._invalidate(match, conflict)
            match.touch()
            await self._memories.put(match)

            existing.append(conflict)
            result.conflicted.append(conflict.id)
            log_event(
                logger,
                "memory.conflict",
                session_id=session.id,
                existing_id=match.id,
                new_id=conflict.id,
                field=self._contradiction_field(match, candidate),
            )
            return

        self._merge(match, candidate, session)
        await self._memories.put(match)
        result.updated.append(match.id)

    @staticmethod
    def _create(candidate: MemoryCandidate, session: Session) -> Memory:
        return Memory(
            user_id=session.user_id,
            kind=candidate.kind,
            key=candidate.key,
            name=candidate.name,
            content=candidate.content,
            basis=candidate.basis,
            subject=candidate.subject,
            owner_evidence=candidate.owner_evidence,
            attributes=dict(candidate.attributes),
            source_session_ids=[session.id],
            source_quotes=(
                [candidate.source_quote] if candidate.source_quote else []
            ),
            confidence=candidate.confidence,
            mention_count=1,
            first_seen=session.started_at,
            last_seen=session.started_at,
            # Phase E. We know when we were told; we almost never know when
            # the fact became true, so `valid_from` mirrors it rather than
            # inventing precision on the axis the feature rests on.
            observed_at=session.started_at,
            valid_from=session.started_at,
            # Every intake starts short-term, with a deadline for deciding
            # about it. No call site may set a layer; `_promote` is the only
            # writer of anything else.
            layer=MemoryLayer.SHORT_TERM,
            adjudicate_by=session.started_at
            + timedelta(days=ADJUDICATION_DAYS),
        )

    @staticmethod
    def _promotion_rule(memory: Memory) -> str | None:
        """Which rule, if any, promotes this fact. Deterministic, in code.

        Order is the order of evidence quality, and the first match wins:

            user_corrected     a person edited it. Nothing outranks that.
            corroborated       two or more distinct conversations
            decided_and_dated  a commitment or decision with a confident date

        The third is the only one that promotes on a single conversation, and
        it is narrow on purpose: a dated decision is the one shape where one
        hearing is already a commitment to something checkable. Everything
        else waits for a second conversation, which is what the short-term
        layer is for.

        `None` means not yet - never "no". An unpromoted fact stays
        short-term, stays searchable, and is asked about again next time.
        """
        if memory.corrected_at is not None:
            return PROMOTED_CORRECTED
        if len(set(memory.source_session_ids)) >= CORROBORATING_SESSIONS:
            return PROMOTED_CORROBORATED
        if (
            memory.basis is MemoryBasis.DECIDED
            and memory.attributes.get("due_resolution")
            == DateResolution.CONFIDENT.value
        ):
            return PROMOTED_DECIDED
        return None

    @staticmethod
    def _promote(memory: Memory, rule: str, *, when: datetime) -> None:
        """The only writer of `LONG_TERM`.

        Their rule, kept verbatim because it is the point of having layers at
        all: "no generic batch pass, call-site promotion, or user-asserted
        fast track may bypass consolidation". Three lines, one caller pattern,
        and a test that asserts nothing else sets the field.
        """
        memory.layer = MemoryLayer.LONG_TERM
        memory.promoted_at = when
        memory.promotion_basis = rule
        memory.adjudicate_by = None

    async def adjudicate(self, user_id: str) -> AdjudicationResult:
        """Decide what the short-term layer has been holding.

        Runs from the daily pass. Promotes what the rules above justify,
        leaves the rest short-term, and counts what is overdue a judgement so
        that "nothing is being adjudicated" is a number somebody can see
        rather than a silence.

        Deliberately not a delete pass. Nothing here removes a fact, hides
        one, or lowers a confidence: the deadline exists to force a decision,
        and "not yet" is one of the decisions it may force.
        """
        now = utc_now()
        result = AdjudicationResult()

        for memory in await self._memories.list(user_id=user_id):
            if memory.layer is not MemoryLayer.SHORT_TERM:
                continue
            if memory.valid_to is not None:
                # Closed but not archived. `_retire` always sets both, so
                # this is damage rather than a state - counted, skipped, and
                # never promoted on the way past.
                result.inconsistent += 1
                continue

            rule = self._promotion_rule(memory)
            if rule is None:
                result.held += 1
                if memory.needs_adjudication:
                    result.overdue += 1
                continue

            self._promote(memory, rule, when=now)
            memory.touch()
            await self._memories.put(memory)
            result.promoted.append(memory.id)
            result.by_rule[rule] = result.by_rule.get(rule, 0) + 1

        log_event(
            logger,
            "memory.adjudicated",
            user_id=user_id,
            promoted=len(result.promoted),
            held=result.held,
            overdue=result.overdue,
            inconsistent=result.inconsistent,
            **result.by_rule,
        )
        return result

    async def current_version(self, memory_id: str) -> Memory:
        """Follow this memory's lineage to the row that is live.

        The chain has always been written and never followed - `_current_for`
        answers the same question by matching on `key`, which a user
        correction can change. See `core/lineage.py`.
        """
        rows = {row.id: row for row in await self._memories.list()}

        def successor(key: str) -> str | None:
            row = rows.get(key)
            return row.superseded_by if row is not None else None

        root = resolve_root(memory_id, successor)
        resolved = rows.get(root)
        if resolved is None:
            raise NotFoundError(f"Memory not found: {memory_id}")
        return resolved

    @staticmethod
    def _retire(old: Memory, new: Memory | None, *, reason: str) -> None:
        """The one way a memory stops being current. No others.

        Every retirement went through its own code before this: the supersede
        path and the conflict path shared `_invalidate`, `resolve_conflict`
        closed its rivals by hand, and `correct` did a third thing. Three
        writers of the same transition is three places for them to drift, and
        two of them already had: only one set `correction`, and none set a
        layer.

        Their rule is "exactly one terminal route settles each pending item".
        This is it. `reason` says which route took it, and goes on the row.
        """
        old.layer = MemoryLayer.ARCHIVE
        old.retired_reason = reason
        old.superseded_by = new.id if new is not None else old.superseded_by

        closed_at = new.heard_at if new is not None else utc_now()
        old.valid_to = closed_at
        # A fact cannot stop being true before it started: a conversation
        # recorded out of order would otherwise produce a negative interval
        # that every as-of query would then mishandle.
        if old.valid_to < old.became_true_at:
            old.valid_to = old.became_true_at

    @staticmethod
    def _invalidate(old: Memory, new: Memory) -> None:
        """Close the old version's validity at the moment we heard the new one.

        This is the difference phase E makes. `conflicts_with` records *that*
        two statements disagree; it cannot say which was believed in March.
        Closing the interval makes "what did we think then", "when did it
        change" and "how many times has it changed" answerable from the same
        rows.

        Nothing is deleted. The old row stays readable, and its own
        `superseded_by` is what makes the chain walkable in order.
        """
        MemoryService._retire(old, new, reason=RETIRED_SUPERSEDED)

    @staticmethod
    def _merge(
        memory: Memory, candidate: MemoryCandidate, session: Session
    ) -> None:
        if session.id not in memory.source_session_ids:
            memory.source_session_ids.append(session.id)
            # Only a genuinely new conversation counts as another mention.
            memory.mention_count += 1
            # Corroboration across conversations raises confidence, with a
            # ceiling so nothing ever reads as certain.
            memory.confidence = min(0.99, memory.confidence + 0.1)

        if (
            candidate.source_quote
            and candidate.source_quote not in memory.source_quotes
        ):
            memory.source_quotes.append(candidate.source_quote)

        # Prefer the fuller name: "Manan Dudeja" over "Manan".
        if len(candidate.name) > len(memory.name):
            memory.name = candidate.name

        for key, value in candidate.attributes.items():
            memory.attributes.setdefault(key, value)

        # A commitment later confirming what was first only a stated need
        # upgrades the row; the reverse never downgrades it. Settledness is
        # earned once.
        if (
            candidate.basis is MemoryBasis.DECIDED
            and memory.basis is not MemoryBasis.DECIDED
        ):
            memory.basis = MemoryBasis.DECIDED
            memory.attributes["act"] = candidate.attributes.get(
                "act", memory.attributes.get("act", "")
            )
        if not memory.subject and candidate.subject:
            memory.subject = candidate.subject
        # Better evidence for the owner replaces weaker evidence, and with it
        # the owner itself: a later conversation that names the person is how
        # a demoted "unknown" is meant to be repaired.
        if candidate.owner_evidence and OwnerEvidence(
            candidate.owner_evidence
        ).is_attributed:
            previous = memory.attributes.get("owner_evidence")
            if not previous or not OwnerEvidence(previous).is_attributed:
                memory.attributes["owner"] = candidate.attributes.get(
                    "owner", memory.attributes.get("owner", OWNER_UNKNOWN)
                )
                memory.attributes["owner_evidence"] = candidate.owner_evidence
                memory.owner_evidence = candidate.owner_evidence

        if memory.first_seen is None or session.started_at < memory.first_seen:
            memory.first_seen = session.started_at
        if memory.last_seen is None or session.started_at > memory.last_seen:
            memory.last_seen = session.started_at
            # The newest statement wins for display; older ones survive in the
            # quotes and, on a contradiction, as their own row.
            memory.content = candidate.content

        memory.touch()

    def _resolve(
        self, candidate: MemoryCandidate, existing: list[Memory]
    ) -> Memory | None:
        """Find the memory this candidate refers to, if any.

        Among several versions of one key, the **currently valid** one wins,
        most recently heard first. Returning any version would make each new
        change invalidate whichever row happened to be stored first: with
        four statements about a launch date, the January version would be
        closed four times while the March and May versions stayed "current",
        and the change count would read 1 instead of 3. That only shows up
        past two versions, which is why it survived phase E's first pass.
        """
        same_kind = [m for m in existing if m.kind is candidate.kind]

        same_key = [m for m in same_kind if m.key == candidate.key]
        if same_key:
            current = [m for m in same_key if m.is_current]
            pool = current or same_key
            return max(pool, key=lambda m: m.heard_at)

        # People and projects get fuzzy name matching, so "Manan" and "Manan
        # Dudeja" do not become two entities. Facts do not: two differently
        # worded facts are usually genuinely different.
        if candidate.kind not in (MemoryKind.PERSON, MemoryKind.PROJECT):
            return None

        best: Memory | None = None
        best_ratio = 0.0
        for memory in same_kind:
            ratio = self._name_similarity(candidate.name, memory.name)
            if ratio > best_ratio:
                best, best_ratio = memory, ratio
        return best if best_ratio >= ENTITY_MATCH_THRESHOLD else None

    @staticmethod
    def _name_similarity(left: str, right: str) -> float:
        a, b = normalise(left), normalise(right)
        if not a or not b:
            return 0.0
        if a == b:
            return 1.0
        a_tokens, b_tokens = set(a.split()), set(b.split())
        # "manan" vs "manan dudeja": one name's tokens contain the other's.
        if a_tokens and b_tokens and (a_tokens <= b_tokens or b_tokens <= a_tokens):
            return 1.0
        return quote_similarity(a, b)

    def _find_superseded(
        self, candidate: MemoryCandidate, existing: list[Memory]
    ) -> Memory | None:
        """Find the earlier fact that `candidate.supersedes` describes.

        Conservative on purpose: with no hint from the extractor, or no clear
        match, this returns None and the item is simply stored as new. A
        missed conflict is a far smaller harm than wrongly telling someone two
        unrelated commitments contradict each other.
        """
        hint = (candidate.supersedes or "").strip()
        if not hint or candidate.kind is not MemoryKind.FACT:
            return None

        project = normalise(candidate.attributes.get("project", ""))
        best: Memory | None = None
        best_ratio = 0.0

        for memory in existing:
            if memory.kind is not MemoryKind.FACT:
                continue
            if memory.conflicts_with:
                continue  # already superseded once; leave the chain alone
            if project and normalise(
                memory.attributes.get("project", "")
            ) not in (project, ""):
                continue

            # Compare the hint against the stored fact's own wording and the
            # quote that produced it.
            haystack = f"{memory.name} {memory.content} {' '.join(memory.source_quotes)}"
            ratio = max(
                quote_similarity(hint, memory.name),
                quote_similarity(hint, haystack),
            )
            if ratio > best_ratio:
                best, best_ratio = memory, ratio

        return best if best_ratio >= SUPERSEDES_MATCH_THRESHOLD else None

    @staticmethod
    def _may_close(candidate: MemoryCandidate, existing: Memory) -> bool:
        """Whether this candidate is settled enough to close `existing`.

        Only one combination is refused: an *observed* statement closing a
        *decided* one. "We need the deck by Friday" restates a need; it does
        not overturn "we decided the deck ships Tuesday", and before this a
        passing requirement could invalidate a decision and become the current
        answer to "when does the deck ship?".

        Everything else is allowed, including a decided statement closing
        another decided one - that is a real change of mind and exactly what
        the bi-temporal rows exist to record. Two observed statements
        disagreeing is also a genuine conflict worth surfacing: neither is
        authoritative, so neither gets to win silently.
        """
        return not (
            candidate.basis is MemoryBasis.OBSERVED
            and existing.basis is MemoryBasis.DECIDED
        )

    @staticmethod
    def _contradiction_field(memory: Memory, candidate: MemoryCandidate) -> str:
        for field in ("due_date", "owner"):
            old, new = memory.attributes.get(field), candidate.attributes.get(field)
            if old and new and old != new:
                return field
        return "unknown"

    @staticmethod
    def _contradicts(memory: Memory, candidate: MemoryCandidate) -> bool:
        """True when the same fact now carries a different date or owner.

        Only a *changed* value counts. Newly learning a date we did not have
        before is new information, not a contradiction.
        """
        for field in ("due_date", "owner"):
            old = memory.attributes.get(field)
            new = candidate.attributes.get(field)
            if not old or not new or old == new:
                continue
            if field == "owner" and "unknown" in (old, new):
                # Learning the owner of a previously unowned item is not a
                # contradiction.
                continue
            return True
        return False

    # --- reading ----------------------------------------------------------

    def _forget_cached_examples(self, user_id: str) -> None:
        """Any memory mutation makes the cached negative examples stale."""
        if self._rejections is not None:
            self._rejections.invalidate(user_id)

    async def get(self, memory_id: str) -> Memory:
        memory = await self._memories.get(memory_id)
        if memory is None:
            raise NotFoundError(f"Memory not found: {memory_id}")
        return memory

    async def list_memories(
        self,
        *,
        user_id: str | None = None,
        kind: MemoryKind | None = None,
        project: str | None = None,
        conflicts_only: bool = False,
    ) -> list[Memory]:
        filters: dict[str, object] = {}
        if user_id:
            filters["user_id"] = user_id
        if kind:
            filters["kind"] = kind
        memories = await self._memories.list(**filters)

        if project:
            wanted = normalise(project)
            memories = [
                m
                for m in memories
                if normalise(m.attributes.get("project", "")) == wanted
                or (m.kind is MemoryKind.PROJECT and normalise(m.name) == wanted)
            ]
        if conflicts_only:
            memories = [m for m in memories if m.has_conflict]

        return sorted(
            memories,
            key=lambda m: (m.last_seen or m.created_at),
            reverse=True,
        )

    async def search(
        self, query: str, *, user_id: str | None = None, limit: int = 20
    ) -> list[MemoryHit]:
        """Keyword search across names, content and source quotes.

        Deliberately simple: with a corpus of one person's conversations,
        token overlap is debuggable and good enough. Revisit when "what did we
        decide about the pitch" starts missing "investor deck".

        Results are collapsed by lineage, so one logical fact takes one slot.
        Before this, a deadline moved twice matched three times and filled
        three of the user's twenty results with the same thing said on
        different days.

        A match against a superseded version still counts, and resolves to the
        live one. That is the useful behaviour rather than a concession:
        someone searching "Friday" for a deadline that has since moved off
        Friday is looking for exactly this fact, and the answer they need is
        the current version of it.
        """
        terms = [
            term
            for term in normalise(query).split()
            if term and term not in STOPWORDS
        ]
        if not terms:
            return []

        memories = await self.list_memories(user_id=user_id)
        hits: list[MemoryHit] = []
        for memory in memories:
            name = normalise(memory.name)
            content = normalise(memory.content)
            quotes = normalise(" ".join(memory.source_quotes))

            score = 0.0
            matched: list[str] = []
            for term in terms:
                if term in name:
                    score += 3.0
                    matched.append(term)
                elif term in content:
                    score += 2.0
                    matched.append(term)
                elif term in quotes:
                    score += 1.0
                    matched.append(term)

            if score <= 0:
                continue
            # Corroborated memories outrank one-off mentions on equal matches.
            score += min(memory.mention_count, 5) * 0.1 + memory.confidence * 0.1
            hits.append(
                MemoryHit(memory=memory, score=round(score, 3), matched_terms=matched)
            )

        hits.sort(key=lambda hit: (hit.score, hit.memory.id), reverse=True)
        return self._collapse_hits(hits, memories)[:limit]

    @staticmethod
    def _collapse_hits(
        hits: Sequence[MemoryHit], memories: Sequence[Memory]
    ) -> list[MemoryHit]:
        """One hit per logical memory, scored by its best-matching version."""
        rows = {row.id: row for row in memories}
        successors = {row.id: row.superseded_by for row in memories}

        out: list[MemoryHit] = []
        taken: set[str] = set()
        for hit in hits:
            root = resolve_root_in(hit.memory.id, successors)
            if root in taken:
                continue
            taken.add(root)
            live = rows.get(root)

            # A9: the index proposes, the ledger disposes. A fact retired
            # with no successor - `resolved_against`, say - has no live
            # version to answer with, and answering with the retired row
            # would present a settled question as an open one. The lineage
            # collapse cannot catch this on its own: there is nothing to
            # collapse to.
            resolved = live if live is not None else hit.memory
            if resolved.layer is MemoryLayer.ARCHIVE:
                continue

            if live is None or live.id == hit.memory.id:
                out.append(hit)
                continue
            # Keep the score and the terms that matched - they are why this
            # fact surfaced - but answer with the version that is true now.
            out.append(
                MemoryHit(
                    memory=live,
                    score=hit.score,
                    matched_terms=hit.matched_terms,
                )
            )
        return out

    # --- deletion ---------------------------------------------------------

    async def delete(
        self, memory_id: str, *, remember_as_example: bool = True
    ) -> None:
        """User correction: remove a memory and unlink it from its conflicts.

        The removal is also a judgement, and `remember_as_example` keeps it:
        the wording is recorded as a negative example so extraction stops
        producing the same wrong fact (`services/rejections.py`). Pass False
        when the reason for deleting is that the content should not exist
        anywhere — a rejection record would preserve exactly what the user
        asked to be rid of.
        """
        memory = await self.get(memory_id)
        if remember_as_example and self._rejections is not None:
            await self._rejections.record(memory)
        for other_id in memory.conflicts_with:
            other = await self._memories.get(other_id)
            if other is None:
                continue
            other.conflicts_with = [
                value for value in other.conflicts_with if value != memory_id
            ]
            other.touch()
            await self._memories.put(other)
        # A10: the tombstone is already committed above, before any cleanup,
        # so a crash here leaves the fact suppressed rather than resurrectable.
        # The projection is cleaned up for hygiene only - a key like
        # "fact:investor pitch:send the forms" is itself content - because
        # serving is already governed by hydration against this ledger.
        if self._graph is not None:
            try:
                await self._graph.forget_memory(memory.user_id, memory_id)
            except Exception:  # pragma: no cover - cleanup is not the record
                logger.exception("graph.forget_failed")

        await self._memories.delete(memory_id)
        self._forget_cached_examples(memory.user_id)
        log_event(logger, "memory.deleted", memory_id=memory_id)

    # --- human corrections -------------------------------------------------

    async def resolve_conflict(self, memory_id: str) -> Memory:
        """The owner says this row is the right one.

        Detection can only say two statements disagree. Which is true is a
        question about the world, and the person who was there is the only
        one who can answer it. Until now the app could show a conflict and
        offer nothing but Delete, which throws away the losing version and
        with it the record that the fact ever changed.

        The rivals are closed rather than deleted: `as_of` still answers
        "what did we think in February", and `history` still shows the
        change. What is different from an automatic supersede is that these
        rows carry `correction`, so a later recording mentioning the subject
        cannot quietly re-open what a person settled.
        """
        keeper = await self.get(memory_id)
        now = utc_now()
        rejected: list[str] = []

        for rival_id in keeper.conflicts_with:
            rival = await self._memories.get(rival_id)
            if rival is None:
                continue
            rival.conflicts_with = [
                value for value in rival.conflicts_with if value != memory_id
            ]
            self._retire(rival, keeper, reason=RETIRED_RESOLVED)
            rival.correction = "rejected"
            rival.corrected_at = now
            rival.touch()
            await self._memories.put(rival)
            rejected.append(rival.id)

        keeper.conflicts_with = []
        # Whatever closed it, the person has now said it stands - so it comes
        # back out of the archive, and a person saying so is the strongest
        # promotion evidence there is.
        keeper.valid_to = None
        keeper.superseded_by = None
        keeper.retired_reason = ""
        self._promote(keeper, PROMOTED_USER_CONFIRMED, when=now)
        keeper.correction = "kept"
        keeper.corrected_at = now
        keeper.touch()
        await self._memories.put(keeper)

        self._forget_cached_examples(keeper.user_id)
        log_event(
            logger,
            "memory.conflict_resolved",
            memory_id=keeper.id,
            rejected=rejected,
        )
        return keeper

    async def correct(
        self, memory_id: str, *, content: str, name: str | None = None
    ) -> Memory:
        """The owner rewrites a fact that was recorded wrongly.

        A new version, not an edit in place. Editing in place would leave no
        trace that the app had ever believed something else, which is the
        same mistake as silently overwriting a contradiction.

        The original's source quotes travel with the new row, and
        `correction` marks it, so the app can show "you corrected this" next
        to what was actually heard instead of presenting the new wording as
        something the recording said.
        """
        text = content.strip()
        if not text:
            raise ValidationError("A correction cannot be empty.")

        old = await self.get(memory_id)
        now = utc_now()

        corrected = Memory(
            user_id=old.user_id,
            kind=old.kind,
            key=old.key,
            name=(name or old.name).strip() or old.name,
            content=text,
            attributes=dict(old.attributes),
            source_session_ids=list(old.source_session_ids),
            source_quotes=list(old.source_quotes),
            confidence=old.confidence,
            mention_count=old.mention_count,
            first_seen=old.first_seen,
            last_seen=old.last_seen,
            observed_at=now,
            valid_from=now,
            correction="edited",
            corrected_at=now,
        )

        self._retire(old, corrected, reason=RETIRED_CORRECTED)
        old.correction = "edited"
        old.corrected_at = now
        old.touch()
        await self._memories.put(old)
        await self._memories.put(corrected)

        self._forget_cached_examples(old.user_id)
        log_event(
            logger,
            "memory.corrected",
            memory_id=old.id,
            replacement_id=corrected.id,
        )
        return corrected

    # --- bi-temporal reads (phase E) --------------------------------------

    async def as_of(
        self, *, user_id: str, when: datetime
    ) -> list[Memory]:
        """What was believed true at `when`.

        The question `conflicts_with` could never answer. "What did we think
        the deadline was in February" needs the version whose validity
        interval contained February, not the version that survived.
        """
        rows = await self._memories.list(user_id=user_id)
        return sorted(
            (row for row in rows if row.was_valid_at(when)),
            key=lambda row: row.key,
        )

    async def history(self, *, user_id: str, key: str) -> list[Memory]:
        """Every version of one fact, oldest first.

        Matched on `key` rather than by walking `superseded_by`, because a
        chain can be broken by a hand-deleted row and the key survives that.
        The order is by when each version was heard, which is the order a
        person would narrate the changes in.
        """
        rows = await self._memories.list(user_id=user_id, key=key)
        return sorted(rows, key=lambda row: row.heard_at)

    async def change_count(self, *, user_id: str, key: str) -> int:
        """How many times this fact has been replaced.

        The sentence no to-do list can produce: "your launch date has moved
        four times". It is the number of *closed* intervals, so a fact heard
        once and never revised is zero rather than one.
        """
        versions = await self.history(user_id=user_id, key=key)
        return sum(1 for version in versions if version.valid_to is not None)

    async def changed_facts(self, *, user_id: str) -> list[tuple[str, int]]:
        """Keys that have been revised, most-revised first.

        What a weekly review is built on: the things that keep moving are
        the things worth looking at, and nothing else surfaces them.
        """
        rows = await self._memories.list(user_id=user_id)
        counts: dict[str, int] = {}
        for row in rows:
            if row.valid_to is not None:
                counts[row.key] = counts.get(row.key, 0) + 1
        return sorted(counts.items(), key=lambda pair: -pair[1])

    async def delete_for_session(self, session_id: str) -> int:
        """Remove this session's contribution to memory.

        A memory supported only by this conversation is deleted. One supported
        by others survives with this session detached - deleting it would
        destroy information the user never asked to remove.

        Nothing here is a rejection. The user removed a recording, not a
        reading of it: the fact may have been perfectly correct and simply has
        no evidence left. Feeding it back as a negative example would teach
        extraction to avoid something nobody said was wrong.
        """
        removed = 0
        for memory in await self._memories.list():
            if session_id not in memory.source_session_ids:
                continue
            if len(memory.source_session_ids) == 1:
                await self.delete(memory.id, remember_as_example=False)
                removed += 1
                continue
            memory.source_session_ids = [
                value for value in memory.source_session_ids if value != session_id
            ]
            memory.mention_count = max(1, memory.mention_count - 1)
            memory.touch()
            await self._memories.put(memory)
        if removed:
            log_event(
                logger,
                "memory.session_purged",
                session_id=session_id,
                deleted=removed,
            )
        return removed
