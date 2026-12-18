"""Multi-turn retrieval over your own conversations.

The whole conversational layer is one idea: `ResolvedQuestion` already
describes a complete search - people, a time range, a place, speech acts,
a text filter - so a follow-up is that structure with some dimensions
replaced and the rest left alone. There is no second retrieval system and
no growing prompt; there is a merge.

    "what did Pulkit commit to last week"  people=[Pulkit] time=last week acts=[commitment]
    "what about Manav"                     people=[Manav]  time=last week acts=[commitment]
    "and this week"                        people=[Manav]  time=this week acts=[commitment]

## The rule that matters

Every reply reports which filters are active and which of them the user
did not ask for this turn.

In conversation people stop restating what they believe is shared. By the
third follow-up nobody repeats "about Manav, last week" - and if the
search is still quietly narrowed to it, the answer reads as though it
covered everything. That is the system inventing scope, which is the same
class of failure as inventing a fact, and harder to notice because the
sentences it returns are all real.

So inheritance is never silent. The chips are the feature.

## What the model is and is not allowed to do

It writes prose from the evidence it is handed. It does not retrieve, it
does not remember, and its citations are checked against the supplied
range afterwards - an invented source number is dropped and recorded.
When the filter matched nothing the model is not called at all, which is
both cheaper and removes the one situation where it is most likely to
invent: being asked a question with no material.
"""

from __future__ import annotations

import datetime as dt
import json

from pydantic import ValidationError as PydanticValidationError

from app.core.logging import get_logger, log_event
from app.core.text import extract_json_object
from app.models.ask import AnswerSource, RawAnswer, SourceKind
from app.models.chat import (
    ActiveFilter,
    ChatReply,
    ChatThread,
    ChatTurn,
    FilterOrigin,
    TurnRole,
)
from app.models.feedback import FeedbackTarget
from app.models.questions import (
    QuestionKind,
    ResolvedQuestion,
    ResolvedTimeRange,
)
from app.core.when import TimeRange
from app.repositories.base import Repository
from app.services.feedback import FeedbackService
from app.services.llm.ask_prompts import ASK_SYSTEM_PROMPT
from app.services.llm.base import LLMDriver
from app.services.query import REPLY_IN, Language, language_of
from app.services.questions import QuestionParser

logger = get_logger(__name__)

#: Dimensions a turn can carry, in the order the chips read best.
DIMENSIONS = ("people", "time", "place", "acts", "text")

#: Dimensions a follow-up inherits when it does not mention them.
#:
#: `text` is deliberately absent. It is the only dimension that is the
#: QUESTION rather than the frame - people, days and places are where you
#: are looking, the words are what you are looking for - and carrying it
#: forward was harmful in every case observed in real use:
#:
#:   "Tomorrow?"            -> terms ['tomorrow'], because when.py faces
#:                             backward and does not know future words, so
#:                             they fall through to the text filter
#:   "Day after tomorrow?"  -> terms ['after', 'tomorrow']
#:   "Do you know pulkit"   -> inherited 'after tomorrow', and answered
#:                             with a chemistry assignment
#:
#: That last one is the whole argument. The user changed subject
#: completely and the search did not, so a real sentence was returned as
#: though it were about Pulkit.
INHERITABLE = ("people", "time", "place", "acts")

MAX_SOURCES = 12


def _has(resolved: ResolvedQuestion, dimension: str) -> bool:
    """Whether this turn said anything about that dimension."""
    if dimension == "people":
        # `about_self` counts. "What did I promise" narrows to the account
        # holder just as firmly as naming somebody, and a thread that
        # started there must stay there until the user says otherwise.
        return bool(
            resolved.person_ids or resolved.person_names or resolved.about_self
        )
    if dimension == "time":
        return resolved.time_range is not None or resolved.due is not None
    if dimension == "place":
        return bool(resolved.place)
    if dimension == "acts":
        return bool(resolved.acts) or resolved.actionable_only
    if dimension == "text":
        return bool(resolved.terms)
    return False


def _copy_dimension(
    source: ResolvedQuestion, target: ResolvedQuestion, dimension: str
) -> None:
    if dimension == "people":
        target.person_ids = list(source.person_ids)
        target.person_names = list(source.person_names)
        target.about_self = source.about_self
    elif dimension == "time":
        target.time_range = source.time_range
        target.time_phrase = source.time_phrase
        target.due = source.due
    elif dimension == "place":
        target.place = source.place
    elif dimension == "acts":
        target.acts = list(source.acts)
        target.actionable_only = source.actionable_only
    elif dimension == "text":
        target.terms = list(source.terms)


def _clear_dimension(resolved: ResolvedQuestion, dimension: str) -> None:
    if dimension == "people":
        resolved.person_ids = []
        resolved.person_names = []
        resolved.about_self = False
    elif dimension == "time":
        resolved.time_range = None
        resolved.time_phrase = None
        resolved.due = None
    elif dimension == "place":
        resolved.place = None
    elif dimension == "acts":
        resolved.acts = []
        resolved.actionable_only = False
    elif dimension == "text":
        resolved.terms = []


def _label(resolved: ResolvedQuestion, dimension: str) -> str:
    if dimension == "people":
        if resolved.person_names:
            return ", ".join(resolved.person_names)
        return "you" if resolved.about_self else ""
    if dimension == "time":
        if resolved.due:
            return f"due {resolved.due.label}"
        return resolved.time_range.label if resolved.time_range else ""
    if dimension == "place":
        return resolved.place or ""
    if dimension == "acts":
        if resolved.actionable_only:
            return "commitments"
        return ", ".join(act.value for act in resolved.acts)
    if dimension == "text":
        return " ".join(resolved.terms)
    return ""


def merge(
    previous: ResolvedQuestion | None,
    current: ResolvedQuestion,
    *,
    drop: list[str] | None = None,
) -> tuple[ResolvedQuestion, list[ActiveFilter]]:
    """Fold a follow-up into what the thread had already narrowed to.

    A dimension the user mentioned this turn REPLACES whatever was there.
    A dimension they did not mention is INHERITED. Anything in `drop` is
    cleared and not inherited, which is what a removed chip means.

    Returns the merged plan and the chips that describe it, each marked
    with whether the user said it or it carried over.
    """
    dropped = set(drop or [])
    merged = current.model_copy(deep=True)

    for dimension in DIMENSIONS:
        if dimension in dropped:
            _clear_dimension(merged, dimension)
            continue
        if _has(current, dimension):
            continue  # The user said it; current already holds it.
        if dimension not in INHERITABLE:
            continue  # The topic belongs to the turn that asked it.
        if previous is not None and _has(previous, dimension):
            _copy_dimension(previous, merged, dimension)

    filters: list[ActiveFilter] = []
    for dimension in DIMENSIONS:
        if not _has(merged, dimension):
            continue
        label = _label(merged, dimension)
        if not label:
            continue
        filters.append(
            ActiveFilter(
                dimension=dimension,
                label=label,
                value=dimension,
                origin=(
                    FilterOrigin.SAID
                    if _has(current, dimension)
                    else FilterOrigin.INHERITED
                ),
            )
        )
    return merged, filters


def _apply_frame(
    resolved: ResolvedQuestion,
    *,
    since: dt.datetime | None,
    until: dt.datetime | None,
    label: str | None,
) -> None:
    """Overwrite the time dimension with a window the UI measured.

    This is the one place a constraint enters without having been parsed from
    words, and it is allowed for one reason: dragging an arc of the day ring
    IS the user saying when. Round-tripping that gesture through a phrase and
    back would be a needless place to lose precision the UI already had.

    Both ends are required. Half a window is not a narrower search, it is an
    open-ended one, and silently treating "from 2pm" as "2pm until the end of
    time" is the kind of quiet widening the chips exist to prevent - so an
    incomplete frame is ignored rather than guessed at.
    """
    if since is None or until is None:
        return
    start, end = (since, until) if since <= until else (until, since)
    if start == end:
        return
    resolved.time_range = ResolvedTimeRange(
        start=start, end=end, label=(label or "").strip() or _window_label(start, end)
    )
    resolved.time_phrase = resolved.time_range.label

    # The plan was classified while parsing, before this window existed, so
    # a question whose WORDS named no constraint is still marked UNKNOWN -
    # and `run` refuses an UNKNOWN plan outright. That refusal is right for
    # a question nothing could be made of, and wrong here: "what was going
    # on" is unanswerable as text and perfectly answerable as
    # "18:23 to 18:25". The window is the constraint.
    #
    # Only promoted when the words carried nothing. A question that already
    # classified as, say, a RELATIONSHIP stays one - the window narrows it,
    # it does not change what is being asked.
    if resolved.kind is QuestionKind.UNKNOWN:
        resolved.kind = QuestionKind.TEMPORAL


def _window_label(start: dt.datetime, end: dt.datetime) -> str:
    """A readable fallback, in the window's own offset.

    Only used when the client sends no label. The client should: it knows the
    user's locale and the day being looked at, and this cannot.
    """
    # Built by hand rather than with a format string: the obvious "%-d %b"
    # is a GNU extension and raises on Windows, which is where this is
    # developed.
    def stamp(value: dt.datetime, *, with_date: bool) -> str:
        clock = f"{value.hour:02d}:{value.minute:02d}"
        if not with_date:
            return clock
        return f"{value.day} {value.strftime('%b')} {clock}"

    same_day = start.date() == end.date()
    return f"{stamp(start, with_date=not same_day)}-{stamp(end, with_date=not same_day)}"


def format_utterances(rows: list[dict]) -> str:
    """Number the evidence for the model, one line each.

    Deliberately austere: the date, who was there if known, and the words.
    Nothing summarised, because the model must have no room to prefer its
    own paraphrase to the sentence that was actually said.
    """
    blocks: list[str] = []
    for index, row in enumerate(rows, start=1):
        when = str(row.get("started_at") or "")[:16].replace("T", " ")
        place = row.get("place") or ""
        act = row.get("act") or ""
        header = f"[{index}] ({when}"
        if act:
            header += f", {act}"
        if place:
            header += f", {place}"
        header += ")"
        blocks.append(f'{header}\n    "{row.get("text", "").strip()}"')
    return "\n\n".join(blocks)


_DUE_INTRO = {
    Language.ENGLISH: "Due {when}:",
    Language.HINGLISH: "{when} tak yeh karna hai:",
    Language.HINDI: "{when} तक यह करना है:",
}


def due_list(question: str, when: str, rows: list[dict]) -> str:
    """What falls due in the period asked about, in the words it was filed."""
    things = dict.fromkeys(
        str(row.get("item_title") or row.get("text") or "").strip() for row in rows
    )
    intro = _DUE_INTRO[language_of(question)].format(when=when)
    return "\n".join([intro, *(f"• {thing}" for thing in things if thing)])


def _cite(number: int, row: dict) -> AnswerSource:
    return AnswerSource(
        label=number,
        kind=SourceKind.CONVERSATION,
        # The utterance's own id, so a tap lands on the sentence rather
        # than the top of the conversation.
        id=str(row.get("id") or row.get("session_id") or ""),
        title=(row.get("text") or "")[:80],
        session_id=row.get("session_id") or None,
        occurred_at=row.get("started_at"),
        quotes=[(row.get("text") or "").strip()],
    )


CHAT_USER_TEMPLATE = """\
The user is looking through their own recorded conversations.

THE SEARCH THAT PRODUCED THESE SENTENCES
{filters}

THEIR QUESTION
{question}

SENTENCES THAT MATCHED (these are the only things you know)
{sources}

Answer in two or three sentences at most, in plain language, citing the
numbers you used. If the sentences do not actually answer the question,
say what they do show instead - that is useful and a guess is not.
"""


class ChatService:
    """Threads, the merge, and a model kept on a short leash."""

    def __init__(
        self,
        *,
        questions: QuestionParser,
        threads: Repository[ChatThread],
        llm: LLMDriver | None = None,
        feedback: FeedbackService | None = None,
    ) -> None:
        self._feedback = feedback
        self._questions = questions
        self._threads = threads
        self._llm = llm

    async def thread(self, thread_id: str) -> ChatThread | None:
        return await self._threads.get(thread_id)

    async def threads_for(self, user_id: str) -> list[ChatThread]:
        rows = await self._threads.list(user_id=user_id)
        return sorted(rows, key=lambda t: t.updated_at, reverse=True)

    async def send(
        self,
        text: str,
        *,
        user_id: str,
        tz: str = "UTC",
        thread_id: str | None = None,
        drop: list[str] | None = None,
        reset: bool = False,
        since: dt.datetime | None = None,
        until: dt.datetime | None = None,
        time_label: str | None = None,
        now: dt.datetime | None = None,
    ) -> ChatReply:
        thread = await self._load(thread_id, user_id)
        previous = None if reset else thread.state

        # The previous answer's time range anchors phrases that only mean
        # something in context. "That day" is unresolvable on its own and
        # obvious as a follow-up, which is exactly the gap phase D left
        # open for want of somewhere to keep the last answer.
        anchors: list[TimeRange] | None = None
        if previous is not None and previous.time_range is not None:
            anchors = [
                TimeRange(
                    start=previous.time_range.start,
                    end=previous.time_range.end,
                    label=previous.time_range.label,
                )
            ]

        current = await self._questions.parse(
            text, user_id=user_id, tz=tz, now=now, anchor_ranges=anchors
        )
        _apply_frame(current, since=since, until=until, label=time_label)
        merged, filters = merge(previous, current, drop=drop)

        thread.turns.append(ChatTurn(role=TurnRole.USER, text=text.strip()))

        # Clarification short-circuits everything: a guessed constraint
        # returns real sentences from the wrong moment, which reads as an
        # answer. Asking is what a person would do.
        if merged.needs_clarification:
            turn = ChatTurn(
                role=TurnRole.ASSISTANT,
                text=merged.clarifications[0].question,
                resolved=merged,
                filters=filters,
                clarification=merged.clarifications[0],
            )
            return await self._finish(thread, turn, state=previous)

        answer = await self._questions.run(
            merged, user_id=user_id, limit=MAX_SOURCES
        )

        if not answer.utterances:
            # No evidence means no model call. Cheaper, deterministic, and
            # it removes the one place a model is most likely to invent.
            #
            # A text term that found nothing does NOT become the thread's
            # context. Typing "sup" resolves to a text search for "sup",
            # matches nothing, and if it stuck then every later question
            # would be silently filtered by a greeting.
            #
            # Only the TEXT dimension is discarded, not the whole state.
            # The structural filters are the frame the user is exploring -
            # asking about Pulkit last week and finding nothing does not
            # mean they have stopped asking about last week - while the
            # text term is the specific probe that just failed. Throwing
            # away the frame because the probe missed would make every
            # empty result reset the conversation.
            kept = merged.model_copy(deep=True)
            _clear_dimension(kept, "text")

            turn = ChatTurn(
                role=TurnRole.ASSISTANT,
                text=answer.verdict,
                resolved=merged,
                filters=filters,
                total=answer.total,
            )
            return await self._finish(thread, turn, state=kept)

        if merged.due is not None:
            # A list of what is due is the list itself. A model asked "what
            # do I do tomorrow" reads sentences about other days and says
            # it found nothing (seen 2026-12-17).
            prose = due_list(text, merged.due.label, answer.utterances)
            cited = [_cite(n, r) for n, r in enumerate(answer.utterances, start=1)]
            dropped_citations: list[int] = []
        else:
            prose, cited, dropped_citations = await self._compose(
                question=text,
                filters=filters,
                rows=answer.utterances,
                user_id=user_id,
            )
        turn = ChatTurn(
            role=TurnRole.ASSISTANT,
            text=prose or answer.verdict,
            resolved=merged,
            filters=filters,
            utterances=answer.utterances,
            total=answer.total,
            sources=cited,
            dropped_citations=dropped_citations,
        )
        return await self._finish(thread, turn, state=merged)

    # --- internals --------------------------------------------------------

    async def _load(self, thread_id: str | None, user_id: str) -> ChatThread:
        if thread_id:
            existing = await self._threads.get(thread_id)
            if existing is not None and existing.user_id == user_id:
                return existing
        return ChatThread(user_id=user_id)

    async def _finish(
        self,
        thread: ChatThread,
        turn: ChatTurn,
        *,
        state: ResolvedQuestion | None,
    ) -> ChatReply:
        thread.turns.append(turn)
        thread.state = state
        if not thread.title:
            thread.title = thread.last_user_text[:60]
        thread.touch()
        await self._threads.put(thread)
        log_event(
            logger,
            "chat.turn",
            thread_id=thread.id,
            kind=turn.resolved.kind.value if turn.resolved else "none",
            filters=[f.dimension for f in turn.filters],
            inherited=[
                f.dimension
                for f in turn.filters
                if f.origin is FilterOrigin.INHERITED
            ],
            results=turn.total,
            dropped_citations=len(turn.dropped_citations),
        )
        return ChatReply(thread_id=thread.id, turn=turn, title=thread.title)

    async def _compose(
        self,
        *,
        question: str,
        filters: list[ActiveFilter],
        rows: list[dict],
        user_id: str,
    ) -> tuple[str, list[AnswerSource], list[int]]:
        """Prose from the evidence, with every citation checked."""
        if self._llm is None:
            return "", [], []

        described = (
            ", ".join(f"{f.dimension}: {f.label}" for f in filters)
            or "everything recorded"
        )
        prompt = CHAT_USER_TEMPLATE.format(
            filters=described,
            question=question.strip(),
            sources=format_utterances(rows),
        ) + REPLY_IN[language_of(question)]
        if self._feedback is not None:
            prompt += await self._feedback.prompt_block(
                user_id, FeedbackTarget.ANSWER
            )
        try:
            response = await self._llm.complete_json(
                system=ASK_SYSTEM_PROMPT, user=prompt
            )
            raw = RawAnswer.model_validate_json(
                extract_json_object(response.text)
            )
        except (
            PydanticValidationError,
            json.JSONDecodeError,
            ValueError,
            Exception,
        ) as exc:  # noqa: BLE001 - prose is a convenience, never the answer
            log_event(logger, "chat.compose_failed", reason=str(exc)[:200])
            return "", [], []

        cited: list[AnswerSource] = []
        dropped: list[int] = []
        for number in raw.sources:
            # A citation outside the supplied range points at nothing. It
            # is dropped rather than rendered, because a tap-through to a
            # conversation that does not support the claim is worse than
            # no citation at all.
            if not 1 <= number <= len(rows):
                dropped.append(number)
                continue
            cited.append(_cite(number, rows[number - 1]))
        return raw.answer.strip(), cited, dropped
