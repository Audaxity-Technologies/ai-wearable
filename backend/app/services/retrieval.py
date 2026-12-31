"""Retrieval over conversations, memories and tasks.

## Meaning first, words second (P1, 2026-12-16)

The text below argued for keywords until "what did we decide about the pitch"
started missing "investor deck". The memory bench measured exactly that
(`evals/memory_bench/`, `docs/PERSONAL_ASSISTANT_MEMORY.md`): keyword ranking
found 0.30 of paraphrased questions in its top three, sentence embeddings
0.80. So when an embedder is configured, rows are ranked by **semantic
similarity**, and BM25 below becomes a bounded boost for exact words - names,
numbers - rather than an equal vote: fusing the two as equals measured worse
than embeddings alone (0.76 against 0.92 hit@3).

A conversation is as similar as its most similar sentence (MaxP), because an
answer usually lives in one line of a long conversation. That sentence is put
first among the item's quotes, so the answer is grounded in what was said,
and `similarity` reports the number. Everything in the sections below still
holds for the keyword half, and is all of retrieval when no embedder is set.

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
from app.core.time_utils import utc_now, zone_of
from app.models.analysis import ConversationAnalysis
from app.models.ask import RetrievalResult, RetrievedItem, SourceKind
from app.models.domain import Session
from app.models.experiences import Experience
from app.models.profile import ProfileLine, Routine, RoutineStatus
from app.models.memory import Memory
from app.models.tasks import Task, TaskStatus
from app.models.utterances import Utterance
from app.repositories.base import Repository
from app.services.embeddings.index import VectorIndex, vector_key
from app.services.memory import STOPWORDS
from app.services.hindi import searchable
from app.services.paraphrase import expand, expansions_for
from app.services.query import QueryReading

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


#: Below this cosine a row is not admitted on meaning alone. Swept on the
#: memory bench through this service (`evals/memory_bench/production.py
#: --sweep`): 0.3-0.5 rank identically (hit@3 0.92), but at 0.5 a question
#: about something never discussed pulls 6 conversations into the answer's
#: context instead of 10; at 0.55 paraphrased questions start to miss. It is
#: not an "I don't know" threshold - no score separates those reliably - only
#: a cut against padding the context with near-misses.
SEMANTIC_FLOOR = 0.5
#: How much the best keyword match this query adds. Swept: 0.05 ranks best
#: (hit@3 0.92; 0.87 at 0.1, 0.84 at 0.2). Bigger boosts buy a little advice
#: recall and pay for it in paraphrase and knowledge-update questions.
KEYWORD_BOOST = 0.05
#: Priors were sized against BM25 values; this puts them on the cosine scale
#: as tie-breakers (an open task under "what is pending" gets +0.1).
PRIOR_SCALE = 0.05
#: Matching sentences added to a conversation's quotes.
EVIDENCE_SPANS = 2
#: Added when the question names a period and the row falls in it. Larger than
#: the gap between a good and a middling match, smaller than a whole one:
#: "what did Priya say yesterday" should still put Priya first.
TIMELY = 0.2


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

    `needs_meaning` says a shared word is not enough to admit the row when
    embeddings are available: it must be about the question. Set for
    experiences, which are offered as advice - measured, "where do we work
    from?" admitted "took two days off work for the surgery" on "work".
    """

    item: RetrievedItem
    fields: dict[str, str]
    prior: float
    prior_alone: bool
    needs_meaning: bool = False


class RetrievalService:
    def __init__(
        self,
        *,
        sessions: Repository[Session],
        analyses: Repository[ConversationAnalysis],
        memories: Repository[Memory],
        tasks: Repository[Task],
        utterances: Repository[Utterance] | None = None,
        vectors: VectorIndex | None = None,
        experiences: Repository[Experience] | None = None,
        routines: Repository[Routine] | None = None,
        profile: Repository[ProfileLine] | None = None,
    ) -> None:
        self._routines = routines
        self._profile = profile
        self._sessions = sessions
        self._analyses = analyses
        self._memories = memories
        self._tasks = tasks
        self._utterances = utterances
        self._vectors = vectors
        self._experiences = experiences

    async def retrieve(
        self,
        query: str,
        *,
        user_id: str | None = None,
        limit: int = DEFAULT_LIMIT,
        reading: QueryReading | None = None,
        tz: str = "UTC",
    ) -> RetrievalResult:
        """`reading` is the question understood (`services/query.py`): its
        English, another wording, Hindi words and dates. Without one the
        question is searched exactly as typed."""
        terms = query_terms(query)
        said = due = None
        if reading is not None:
            english = query_terms(reading.english)
            # Names are typed in Roman letters even inside Hindi, so the
            # original's words stay; they match nothing if they mean nothing.
            terms = list(dict.fromkeys([*english, *terms]))
            said, due = reading.said, reading.due
        if not terms and not (said or due):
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
        if self._experiences is not None:
            for experience in await self._experiences.list(**filters):
                if not experience.is_retired:
                    candidates.append(self._experience(experience))
        if self._routines is not None:
            for routine in await self._routines.list(**filters):
                candidates.append(self._routine(routine))
        if self._profile is not None:
            for line in await self._profile.list(**filters):
                if not line.is_retired:
                    candidates.append(self._profile_line(line))

        # Document frequency spans every retrievable row, including the ones
        # that will score zero: a term they all contain is uninformative
        # whether or not they survive the cut.
        scorer = Scorer(
            [candidate.fields for candidate in candidates],
            query_concepts(terms)
            + ([sorted(set(hindi))] if (hindi := self._hindi(reading)) else []),
        )

        keyword: list[tuple[float, list[str]]] = []
        for index in range(len(candidates)):
            total = 0.0
            matched: list[str] = []
            for field, weight in FIELD_WEIGHTS.items():
                score, forms = scorer.score(index, field, weight)
                total += score
                matched += forms
            keyword.append((total, matched))

        semantic = (
            await self._semantic(
                reading.searches if reading else [query], user_id, candidates
            )
            if user_id
            else None
        )

        items: list[RetrievedItem] = []
        best_keyword = max((total for total, _ in keyword), default=0.0)
        for candidate, (total, matched) in zip(candidates, keyword, strict=True):
            item = candidate.item
            timely = self._timely(item, said, due, tz)
            if semantic is None:
                if (
                    total <= 0
                    and not timely
                    and not (candidate.prior_alone and candidate.prior)
                ):
                    continue
                item.score = round(total + candidate.prior + 10 * timely, 3)
            else:
                similarity, evidence = semantic.get(item.id, (None, []))
                meant = similarity is not None and similarity >= SEMANTIC_FLOOR
                admitted = (
                    meant
                    if candidate.needs_meaning
                    else meant
                    or total > 0
                    or timely
                    or (candidate.prior_alone and candidate.prior)
                )
                if not admitted:
                    continue
                item.similarity = (
                    round(similarity, 3) if similarity is not None else None
                )
                item.score = round(
                    (similarity or 0.0)
                    + (KEYWORD_BOOST * total / best_keyword if best_keyword else 0.0)
                    + PRIOR_SCALE * candidate.prior
                    + TIMELY * timely,
                    3,
                )
                if evidence:
                    item.quotes = list(
                        dict.fromkeys([*evidence, *item.quotes])
                    )[:6]
            item.matched_terms = sorted(set(matched))
            items.append(item)

        items.sort(key=lambda item: (item.score, item.id), reverse=True)
        top = items[:limit]
        for index, item in enumerate(top, start=1):
            item.label = index

        log_event(
            logger,
            "retrieval.completed",
            # How many, never which: they are the person's own words.
            terms=len(terms),
            candidates=len(items),
            returned=len(top),
            kinds=sorted({item.kind.value for item in top}),
            semantic=semantic is not None,
        )
        return RetrievalResult(
            query=query,
            terms=terms,
            items=top,
            expansions=expansions_for(terms),
        )

    @staticmethod
    def _hindi(reading: QueryReading | None) -> list[str]:
        """Hindi words as one concept: one thing said several ways, not
        several things to be rewarded separately. Very short ones are parts
        of other words."""
        words = reading.words if reading else []
        return [w for w in (normalise(word) for word in words) if len(w) > 2]

    @staticmethod
    def _timely(
        item: RetrievedItem,
        said: tuple[dt.date, dt.date] | None,
        due: tuple[dt.date, dt.date] | None,
        tz: str,
    ) -> bool:
        """Is it from, or due in, the period the question names?"""
        if said and item.kind is SourceKind.CONVERSATION and item.occurred_at:
            day = item.occurred_at.astimezone(zone_of(tz)).date()
            if said[0] <= day <= said[1]:
                return True
        return bool(due and item.due_date and due[0] <= item.due_date <= due[1])

    # --- semantic similarity -----------------------------------------------

    async def _semantic(
        self, queries: list[str], user_id: str, candidates: list[_Candidate]
    ) -> dict[str, tuple[float, list[str]]] | None:
        """item id -> (similarity, best-matching sentences), or `None`.

        `None` means "rank on keywords", never an error the user sees: a
        missing model, a failed load or a broken vector file degrades the
        answer's recall, and is logged, but does not stop it being given.
        """
        if self._vectors is None:
            return None
        try:
            texts: dict[str, str] = {}
            owner: dict[str, str] = {}
            spans: dict[str, str] = {}
            for candidate in candidates:
                item = candidate.item
                if item.kind is SourceKind.CONVERSATION:
                    key = vector_key("s", item.id)
                    texts[key] = f"{item.title}. {candidate.fields[CONTENT]}"
                elif item.kind is SourceKind.MEMORY:
                    key = vector_key("m", item.id)
                    texts[key] = f"{item.title}. {candidate.fields[CONTENT]}"
                elif item.kind is SourceKind.EXPERIENCE:
                    key = vector_key("x", item.id)
                    texts[key] = (
                        f"{candidate.fields[TITLE]}. {candidate.fields[CONTENT]}"
                    )
                elif item.kind in (SourceKind.ROUTINE, SourceKind.PROFILE):
                    key = vector_key("r" if item.kind is SourceKind.ROUTINE else "p", item.id)
                    texts[key] = item.content
                else:
                    key = vector_key("t", item.id)
                    texts[key] = item.title
                owner[key] = item.id

            if self._utterances is not None:
                conversations = {
                    c.item.id
                    for c in candidates
                    if c.item.kind is SourceKind.CONVERSATION
                }
                for utterance in await self._utterances.list(user_id=user_id):
                    if utterance.session_id in conversations:
                        key = vector_key("u", utterance.session_id, utterance.id)
                        texts[key] = searchable(utterance.text)
                        owner[key] = utterance.session_id
                        spans[key] = utterance.text

            await self._vectors.sync(user_id, texts)
            # A row is as close as its closest wording of the question.
            similarities: dict[str, float] = {}
            for query in queries:
                vector = await self._vectors.embedder.embed_query(query)
                found = await self._vectors.scores(user_id, vector, texts.keys())
                for key, value in found.items():
                    similarities[key] = max(value, similarities.get(key, -1.0))
        except Exception as error:  # noqa: BLE001 - degrade, and say so
            log_event(
                logger,
                "retrieval.semantic_unavailable",
                error=f"{type(error).__name__}: {error}",
            )
            return None

        best: dict[str, float] = {}
        evidence: dict[str, list[tuple[float, str]]] = {}
        for key, similarity in similarities.items():
            item_id = owner.get(key)
            if item_id is None:
                continue
            best[item_id] = max(best.get(item_id, -1.0), similarity)
            if key in spans and similarity >= SEMANTIC_FLOOR:
                evidence.setdefault(item_id, []).append((similarity, spans[key]))

        return {
            item_id: (
                similarity,
                [
                    text
                    for _, text in sorted(
                        evidence.get(item_id, []), reverse=True
                    )[:EVIDENCE_SPANS]
                ],
            )
            for item_id, similarity in best.items()
        }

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

    def _experience(self, experience: Experience) -> _Candidate:
        """A decision with what came of it: the advisor's material.

        Its quotes are the person's own lines, lesson first - an answer that
        cites an experience cites what was said, not the summary of it.
        """
        lesson = ""
        if experience.lesson:
            lesson = (
                f" Lesson (their words): {experience.lesson}"
                if experience.lesson_said
                else f" Lesson (inferred from the outcome): {experience.lesson}"
            )
        outcome = (
            f" Outcome: {experience.outcome}."
            if experience.outcome
            else " Outcome: not yet known."
        )
        quotes = [
            e.text
            for e in (
                *experience.lesson_evidence,
                *experience.outcome_evidence,
                *experience.decision_evidence,
            )
        ]
        return _Candidate(
            item=RetrievedItem(
                label=0,
                kind=SourceKind.EXPERIENCE,
                id=experience.id,
                session_id=(
                    experience.decision_evidence[0].session_id
                    if experience.decision_evidence
                    else None
                ),
                title=experience.decision,
                content=f"Decision: {experience.decision}.{outcome}{lesson}",
                quotes=list(dict.fromkeys(quotes))[:6],
                occurred_at=experience.decided_at,
            ),
            fields={
                TITLE: f"{experience.situation} {experience.decision}",
                CONTENT: f"{experience.outcome} {experience.lesson}",
                QUOTE: " ".join(quotes),
                TRANSCRIPT: "",
            },
            # Confirmed by the person outranks proposed, on a tie.
            prior=1.0 if experience.basis.value == "decided" else 0.0,
            prior_alone=False,
            needs_meaning=True,
        )

    def _routine(self, routine: Routine) -> _Candidate:
        """A rhythm: "Tuesdays around ten with Pulkit". Answers "when do I
        usually..." - and an advisor told "you meet Pulkit on Tuesdays" can
        say when to raise something."""
        state = "" if routine.status is RoutineStatus.ACTIVE else " (no longer happening)"
        return _Candidate(
            item=RetrievedItem(
                label=0,
                kind=SourceKind.ROUTINE,
                id=routine.id,
                session_id=routine.session_ids[-1] if routine.session_ids else None,
                title="Routine" + state,
                content=routine.description + state,
                occurred_at=routine.last_seen,
            ),
            fields={
                TITLE: " ".join([*routine.people, routine.place or "", "routine usually weekly"]),
                CONTENT: routine.description,
                QUOTE: "",
                TRANSCRIPT: "",
            },
            prior=0.0,
            prior_alone=False,
            needs_meaning=True,
        )

    def _profile_line(self, line: ProfileLine) -> _Candidate:
        """Who the person is. Its quotes are their own lines, so an answer
        citing it cites what they said."""
        quotes = [line.quote] if line.quote else []
        quotes += [e.text for e in line.evidence if e.text not in quotes]
        return _Candidate(
            item=RetrievedItem(
                label=0,
                kind=SourceKind.PROFILE,
                id=line.id,
                session_id=line.source_session_ids[0] if line.source_session_ids else None,
                title=f"Profile - {line.section.value}",
                content=f"{line.text} (it may have been someone else)" if line.unsure else line.text,
                quotes=quotes[:4],
                occurred_at=line.updated_at,
            ),
            fields={
                TITLE: line.section.value,
                CONTENT: line.text,
                QUOTE: " ".join(quotes),
                TRANSCRIPT: "",
            },
            prior=1.0 if line.basis.value == "decided" else 0.0,
            prior_alone=False,
            needs_meaning=True,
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
                due_date=task.due_date,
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
