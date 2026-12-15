"""Retrieval over conversations, memories and tasks.

Keyword and metadata scoring, as the architecture doc commits to. With one
person's conversations this beats a vector database on every axis that matters
early: it is debuggable (you can see exactly which term matched), it has no
index to keep in sync, and it fails visibly rather than returning plausible
nonsense. Revisit when "what did we decide about the pitch" starts missing
"investor deck" — alias lists first, embeddings only if those stop being
enough.

## What a match is worth

Field weights say where a hit landed: a title outranks a transcript. They
cannot say how much the hit told us, and term presence × weight gets two things
wrong that matter in a real history.

A word in every conversation scores as highly as a word in two. Ask "supplier
enclosure" of twenty supplier standups and one call that mentioned the
enclosure, and the standups win on twenty title hits for a word that cannot
distinguish them, while the only conversation that answers the question sits
outside the window. And a long transcript gets more chances to match than a
precise title, so volume beats precision.

So each hit is weighted by **how surprising it is** (inverse document
frequency over this query's candidates) and **how long the field it landed in
was**, relative to the average length of that same field. That is BM25F:
`core/ranking.py` owns the arithmetic, and the field weights below stay exactly
what they were. One explainable number, not two rankers voting.

Document frequency is measured over the candidate set rather than a global
corpus, which is the point: "appears in all of them" is uninformative *for this
question*, whatever the rest of the history looks like.

Three source types are searched, because a question can be answered by
different kinds of evidence:

- **conversations** - what was actually said, and when
- **memories**      - what we concluded across conversations
- **tasks**         - what is still outstanding
"""

from __future__ import annotations

import datetime as dt
from typing import NamedTuple

from app.core.logging import get_logger, log_event
from app.core.ranking import Scorer
from app.core.text import normalise
from app.core.time_utils import utc_now
from app.models.analysis import ConversationAnalysis
from app.models.ask import RetrievalResult, RetrievedItem, SourceKind
from app.models.domain import Session
from app.models.memory import Memory
from app.models.tasks import Task, TaskStatus
from app.repositories.base import Repository
from app.services.memory import STOPWORDS
from app.services.paraphrase import expand, expansions_for

logger = get_logger(__name__)

DEFAULT_LIMIT = 8

#: Field weights. A hit in a title or a name is a stronger signal than one
#: buried in a transcript. These multiply the BM25 value of the hit; they no
#: longer stand in for it.
WEIGHT_TITLE = 3.0
WEIGHT_CONTENT = 2.0
WEIGHT_QUOTE = 1.5
WEIGHT_TRANSCRIPT = 1.0

#: The four field buckets every retrievable row is projected into, so one
#: scorer covers conversations, memories and tasks and their lengths are
#: compared against the right average.
TITLE = "title"
CONTENT = "content"
QUOTE = "quote"
TRANSCRIPT = "transcript"

#: Questions about outstanding work should surface tasks even when the
#: wording does not match any particular task's text.
TASK_INTENT_TERMS = frozenset(
    {
        "pending", "outstanding", "overdue", "todo", "todos", "task", "tasks",
        "owe", "owes", "due", "deadline", "deadlines", "promised", "promise",
        "commitments", "commitment", "forget", "forgot", "follow", "remaining",
        "left", "supposed",
    }
)


def query_terms(query: str) -> list[str]:
    """Meaningful tokens from a question, stopwords removed."""
    return [
        term
        for term in normalise(query).split()
        if term and term not in STOPWORDS and len(term) > 1
    ]


def query_concepts(terms: list[str]) -> list[list[str]]:
    """One list of interchangeable surface forms per term, for BM25.

    `expand` returns forms with weight multipliers; BM25 takes the best
    matching form and ignores the multiplier, because a rarer synonym is
    already worth more through its own document frequency.
    """
    return [sorted(expand(term)) for term in terms]


#: Field weight per bucket, applied to the BM25 value of a hit there.
FIELD_WEIGHTS = {
    TITLE: WEIGHT_TITLE,
    CONTENT: WEIGHT_CONTENT,
    QUOTE: WEIGHT_QUOTE,
    TRANSCRIPT: WEIGHT_TRANSCRIPT,
}


class _Candidate(NamedTuple):
    """A row projected into fields, awaiting a score.

    `prior` is evidence the query's words cannot see: how often a memory was
    corroborated, whether it is contradicted, how recent a conversation is,
    whether the question was about outstanding work at all.

    `prior_alone` says whether the prior can carry the row on its own. It can
    for an open task under "what is still pending?", which names no task in
    particular. It cannot for a conversation or a memory: being recent or
    corroborated is not a reason to answer a question it has nothing to do
    with.
    """

    item: RetrievedItem
    fields: dict[str, str]
    prior: float
    prior_alone: bool


class RetrievalService:
    def __init__(
        self,
        *,
        sessions: Repository[Session],
        analyses: Repository[ConversationAnalysis],
        memories: Repository[Memory],
        tasks: Repository[Task],
    ) -> None:
        self._sessions = sessions
        self._analyses = analyses
        self._memories = memories
        self._tasks = tasks

    async def retrieve(
        self,
        query: str,
        *,
        user_id: str | None = None,
        limit: int = DEFAULT_LIMIT,
    ) -> RetrievalResult:
        terms = query_terms(query)
        if not terms:
            # A question made entirely of stopwords retrieves nothing, and the
            # caller will answer honestly rather than guessing.
            return RetrievalResult(query=query, terms=[])

        wants_tasks = bool(set(terms) & TASK_INTENT_TERMS)
        filters = {"user_id": user_id} if user_id else {}
        sessions = {s.id: s for s in await self._sessions.list(**filters)}

        candidates: list[_Candidate] = []
        for analysis in await self._analyses.list():
            session = sessions.get(analysis.session_id)
            if session is not None:  # else it belongs to another user
                candidates.append(self._conversation(analysis, session))
        for memory in await self._memories.list(**filters):
            candidates.append(self._memory(memory))
        for task in await self._tasks.list(**filters):
            candidates.append(self._task(task, wants_tasks))

        # Document frequency spans every retrievable row, including the ones
        # that will score zero: a term they all contain is uninformative
        # whether or not they survive the cut.
        scorer = Scorer(
            [candidate.fields for candidate in candidates],
            query_concepts(terms),
        )

        items: list[RetrievedItem] = []
        for index, candidate in enumerate(candidates):
            total = 0.0
            matched: list[str] = []
            for field, weight in FIELD_WEIGHTS.items():
                score, forms = scorer.score(index, field, weight)
                total += score
                matched += forms

            if total <= 0 and not (candidate.prior_alone and candidate.prior):
                continue

            item = candidate.item
            item.score = round(total + candidate.prior, 3)
            item.matched_terms = sorted(set(matched))
            items.append(item)

        items.sort(key=lambda item: (item.score, item.id), reverse=True)
        top = items[:limit]
        for index, item in enumerate(top, start=1):
            item.label = index

        log_event(
            logger,
            "retrieval.completed",
            terms=terms,
            candidates=len(items),
            returned=len(top),
            kinds=sorted({item.kind.value for item in top}),
        )
        return RetrievalResult(
            query=query,
            terms=terms,
            items=top,
            expansions=expansions_for(terms),
        )

    # --- projecting each kind into the same four fields --------------------

    def _conversation(
        self, analysis: ConversationAnalysis, session: Session
    ) -> _Candidate:
        item_lines = [
            f"{entry.owner}: {entry.title}"
            + (f" (due {entry.due.date.isoformat()})" if entry.due.date else "")
            for entry in analysis.items
        ]
        content = "\n".join(
            filter(None, [analysis.summary, *item_lines, *analysis.projects])
        )
        quotes = [entry.source_quote for entry in analysis.items]

        return _Candidate(
            item=RetrievedItem(
                label=0,
                kind=SourceKind.CONVERSATION,
                id=analysis.session_id,
                session_id=analysis.session_id,
                title=analysis.title or "Conversation",
                content=content or (session.transcript or "")[:800],
                quotes=quotes[:6],
                occurred_at=session.started_at,
            ),
            fields={
                TITLE: (
                    f"{analysis.title} {' '.join(analysis.projects)} "
                    f"{' '.join(p.name for p in analysis.participants)}"
                ),
                CONTENT: content,
                QUOTE: " ".join(quotes),
                # The transcript is scored even though only its first 800
                # characters can reach `content`: a literal phrase ("the
                # Tuesday deadline") often exists nowhere else, and length
                # normalisation is what keeps its size from buying rank.
                TRANSCRIPT: session.transcript or "",
            },
            prior=self._recency_bonus(session.started_at),
            prior_alone=False,
        )

    def _memory(self, memory: Memory) -> _Candidate:
        # Something several conversations corroborated outranks a one-off.
        prior = min(memory.mention_count, 5) * 0.2
        if memory.has_conflict:
            # A contradiction is exactly what a user asking about status
            # needs to see.
            prior += 1.0

        return _Candidate(
            item=RetrievedItem(
                label=0,
                kind=SourceKind.MEMORY,
                id=memory.id,
                session_id=(
                    memory.source_session_ids[-1]
                    if memory.source_session_ids
                    else None
                ),
                title=memory.name,
                content=(
                    memory.content
                    + (
                        " [CONFLICTS with another recorded version]"
                        if memory.has_conflict
                        else ""
                    )
                ),
                quotes=memory.source_quotes[:4],
                occurred_at=memory.last_seen,
            ),
            fields={
                TITLE: memory.name,
                CONTENT: memory.content,
                QUOTE: " ".join(memory.source_quotes),
                TRANSCRIPT: "",
            },
            prior=prior,
            prior_alone=False,
        )

    def _task(self, task: Task, wants_tasks: bool) -> _Candidate:
        due = (
            f"due {task.due_date.isoformat()}"
            if task.due_date
            else (
                f"due {task.due_raw!r} (unconfirmed)"
                if task.due_raw
                else "no deadline"
            )
        )
        open_and_wanted = wants_tasks and task.status is TaskStatus.PENDING

        return _Candidate(
            item=RetrievedItem(
                label=0,
                kind=SourceKind.TASK,
                id=task.id,
                session_id=(
                    task.source_session_ids[-1]
                    if task.source_session_ids
                    else None
                ),
                title=task.title,
                content=(
                    f"Task [{task.status.value}] owner={task.owner}, "
                    f"{due}, from {task.act.value}"
                ),
                quotes=task.source_quotes[:3],
                occurred_at=task.created_at,
            ),
            fields={
                TITLE: task.title,
                CONTENT: f"{task.owner} {task.project or ''}",
                QUOTE: " ".join(task.source_quotes),
                TRANSCRIPT: "",
            },
            # "What is still pending?" names no task in particular, so open
            # tasks are included on intent alone.
            prior=2.0 if open_and_wanted else 0.0,
            prior_alone=open_and_wanted,
        )

    @staticmethod
    def _recency_bonus(when: dt.datetime | None) -> float:
        """A small nudge toward recent conversations.

        Capped low on purpose: recency should break ties, not outrank a
        conversation that actually answers the question.
        """
        if when is None:
            return 0.0
        age_days = (utc_now() - when).days
        if age_days <= 1:
            return 0.5
        if age_days <= 7:
            return 0.25
        return 0.0
