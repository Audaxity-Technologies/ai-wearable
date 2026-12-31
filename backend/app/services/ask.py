"""Grounded question answering.

The pipeline is retrieve -> ground -> answer, with two hard rules:

1. **No retrieval means no LLM call.** When nothing relevant is found the
   service answers honestly and never reaches the model. That is cheaper, it
   is deterministic, and it removes the only situation in which a model is
   most likely to invent something: being asked a question with no material.

2. **Citations are verified.** The model cites sources by number. Any number
   outside the supplied range is dropped and recorded in
   `dropped_citations`, so an invented citation can never become a
   tap-through to a conversation that does not support the claim.

## Advice

"Should I ...?" is answered from the person's own precedents: what they did,
what happened, what they said they learnt (`ADVISE_SYSTEM_PROMPT`). Two
rules are enforced here rather than trusted to the prompt:

3. **No uncited advice.** Advice that cites no supplied source is general
   advice, which this assistant does not give: it is replaced by the honest
   "I haven't seen you face this", flagged `no_precedent`.

4. **Quotes are checked.** Anything the model puts in quotation marks must
   appear in a supplied source. One that does not is reported in
   `unverified_quotes` and the answer is not confident - this is what gets
   read aloud as "you said ...".
"""

from __future__ import annotations

import json
import re

from pydantic import ValidationError as PydanticValidationError

from app.core.logging import get_logger, log_event
from app.core.text import extract_json_object
from app.core.time_utils import utc_now, zone_of
from app.models.ask import (
    AnswerSource,
    AskMode,
    AskResult,
    RawAdvice,
    RawAnswer,
    RetrievalResult,
    RetrievedItem,
)
from app.models.feedback import FeedbackTarget
from app.services import free_time, intent
from app.services.feedback import FeedbackService
from app.services.llm.ask_prompts import (
    ADVISE_SYSTEM_PROMPT,
    ADVISE_USER_TEMPLATE,
    ASK_SYSTEM_PROMPT,
    ASK_USER_TEMPLATE,
    format_sources,
)
from app.services.llm.base import LLMDriver
from app.services.query import REPLY_IN, Language, QueryReader, language_of
from app.services.retrieval import RetrievalService

logger = get_logger(__name__)

NO_MATCH_ANSWER = (
    "I don't have anything about that in your conversations yet."
)
NOTHING_FOUND = {
    Language.ENGLISH: NO_MATCH_ANSWER,
    Language.HINGLISH: "Iske baare mein aapki baaton mein abhi kuch nahi mila.",
    Language.HINDI: "इसके बारे में आपकी बातों में अभी कुछ नहीं मिला।",
}
NO_PRECEDENT_ANSWER = (
    "I haven't seen you face this before, so I can't tell you what your "
    "own experience says about it."
)
#: Found, but no model could write it up. Said in the question's language.
FOUND_ONLY = {
    Language.ENGLISH: (
        "I found where this came up, but could not write the answer just "
        "now. Here is what was said."
    ),
    Language.HINGLISH: (
        "Yeh baat kahan hui thi woh mil gaya, par abhi jawab nahi likh "
        "paaya. Jo kaha gaya tha woh neeche hai."
    ),
    Language.HINDI: (
        "यह बात कहाँ हुई थी वह मिल गया, पर अभी जवाब नहीं लिख पाया। "
        "जो कहा गया था वह नीचे है।"
    ),
}
NOT_FACED = {
    Language.ENGLISH: NO_PRECEDENT_ANSWER,
    Language.HINGLISH: (
        "Maine aapko pehle aisi situation mein nahi dekha, isliye aapke "
        "apne experience se kuch nahi bata sakta."
    ),
    Language.HINDI: (
        "मैंने आपको पहले ऐसी स्थिति में नहीं देखा, इसलिए आपके अपने अनुभव से "
        "कुछ नहीं बता सकता।"
    ),
}

#: Curly quotes pair unambiguously; straight ones pair by position (every
#: second one closes). Single quotes are left alone: they are apostrophes far
#: more often than quotes.
_CURLY = re.compile("\u201c(.*?)\u201d", re.DOTALL)
_SPACE = re.compile(r"\s+")


def _normal(text: str) -> str:
    text = text.replace("\u2019", "'").replace("\u2018", "'").lower()
    return _SPACE.sub(" ", text).strip(" .,;:!?-\u2014")


def quotes_in(answer: str) -> list[str]:
    """Quoted spans of at least two words, in order of appearance."""
    spans = [m.group(1) for m in _CURLY.finditer(answer)]
    spans += answer.split('"')[1::2]
    return [q.strip() for q in spans if len(q.split()) >= 2]


class AskService:
    def __init__(
        self,
        *,
        retrieval: RetrievalService,
        driver: LLMDriver,
        feedback: FeedbackService | None = None,
        reader: QueryReader | None = None,
    ) -> None:
        self._reader = reader or QueryReader(llm=None)
        self._feedback = feedback
        self._retrieval = retrieval
        self._driver = driver

    async def ask(
        self,
        question: str,
        *,
        user_id: str | None = None,
        tz: str = "UTC",
        limit: int = 8,
        mode: AskMode = AskMode.AUTO,
        sees_plan: bool = False,
    ) -> AskResult:
        """`sees_plan`: the app can look in the phone's calendar, so a question
        about their own time is handed back to it. No search and no model."""
        if sees_plan and mode is not AskMode.ADVICE:
            if plan := free_time.read(question, tz=tz):
                log_event(logger, "ask.plan", user_id=user_id, days=plan.days)
                return AskResult(question=question, answer="", grounded=True, plan=plan)
        reading = await self._reader.read(question, tz=tz)
        language = reading.language
        # The original decides first: the rewrite can turn "what did I say I
        # should do" into something that looks like asking for advice.
        mode = intent.resolve(mode, question)
        retrieved = await self._retrieval.retrieve(
            question, user_id=user_id, limit=limit, reading=reading, tz=tz
        )
        if mode is AskMode.ADVICE:
            return await self._advise(
                question, retrieved, tz=tz, user_id=user_id, language=language
            )

        if retrieved.is_empty:
            log_event(
                logger,
                "ask.no_match",
                terms=len(retrieved.terms),
                user_id=user_id,
            )
            return AskResult(
                question=question,
                answer=NOTHING_FOUND[language],
                grounded=False,
                confident=False,
                retrieved_count=0,
            )

        now = utc_now().astimezone(zone_of(tz))
        user_prompt = ASK_USER_TEMPLATE.format(
            today=now.date().isoformat(),
            weekday=now.strftime("%A"),
            tz=tz,
            question=question.strip(),
            sources=format_sources(retrieved.items),
        ) + REPLY_IN[language] + await self._preferences(user_id)

        try:
            response = await self._driver.complete_json(
                system=ASK_SYSTEM_PROMPT, user=user_prompt
            )
        except Exception as exc:
            # An LLM outage must not look like "you never said that".
            log_event(logger, "ask.llm_failed", reason=repr(exc)[:200])
            return self._degraded(question, retrieved, repr(exc)[:300])

        raw, error = self._parse(response.text)
        if raw is None:
            return self._degraded(
                question, retrieved, error, provider=response.provider,
                model=response.model,
            )

        sources, dropped = self._resolve_citations(raw, retrieved)

        log_event(
            logger,
            "ask.answered",
            retrieved=len(retrieved.items),
            cited=len(sources),
            dropped_citations=len(dropped),
            confident=raw.confident,
            provider=response.provider,
        )
        return AskResult(
            question=question,
            answer=raw.answer.strip() or NOTHING_FOUND[language],
            grounded=bool(sources),
            confident=raw.confident and bool(sources),
            sources=sources,
            retrieved_count=len(retrieved.items),
            dropped_citations=dropped,
            provider=response.provider,
            model=response.model,
        )

    # --- advice -----------------------------------------------------------

    async def _advise(
        self,
        question: str,
        retrieved: RetrievalResult,
        *,
        tz: str,
        user_id: str | None,
        language: Language = Language.ENGLISH,
    ) -> AskResult:
        def no_precedent(**extra) -> AskResult:
            return AskResult(
                question=question, answer=NOT_FACED[language], grounded=False,
                confident=False, retrieved_count=len(retrieved.items),
                mode=AskMode.ADVICE.value, no_precedent=True, **extra,
            )

        if retrieved.is_empty:
            log_event(logger, "advice.no_match", user_id=user_id)
            return no_precedent()

        now = utc_now().astimezone(zone_of(tz))
        user_prompt = ADVISE_USER_TEMPLATE.format(
            today=now.date().isoformat(), weekday=now.strftime("%A"), tz=tz,
            question=question.strip(), sources=format_sources(retrieved.items),
        ) + REPLY_IN[language] + await self._preferences(user_id)
        try:
            response = await self._driver.complete_json(
                system=ADVISE_SYSTEM_PROMPT, user=user_prompt
            )
        except Exception as exc:
            log_event(logger, "advice.llm_failed", reason=repr(exc)[:200])
            result = self._degraded(question, retrieved, repr(exc)[:300])
            result.mode = AskMode.ADVICE.value
            return result

        raw, error = self._parse(response.text, RawAdvice)
        if raw is None:
            result = self._degraded(
                question, retrieved, error,
                provider=response.provider, model=response.model,
            )
            result.mode = AskMode.ADVICE.value
            return result
        assert isinstance(raw, RawAdvice)

        sources, dropped = self._resolve_citations(raw, retrieved)
        meta = {
            "provider": response.provider, "model": response.model,
            "dropped_citations": dropped,
        }
        if not sources and not raw.no_precedent:
            # Advice resting on nothing supplied is general advice.
            log_event(logger, "advice.uncited", dropped_citations=len(dropped))
            return no_precedent(**meta)

        answer = raw.answer.strip() or NOT_FACED[language]
        unverified, sources = self._check_quotes(answer, sources, retrieved)
        log_event(
            logger, "advice.answered",
            retrieved=len(retrieved.items), cited=len(sources),
            experiences_cited=sum(1 for s in sources if s.kind.value == "experience"),
            no_precedent=raw.no_precedent, unverified_quotes=len(unverified),
            dropped_citations=len(dropped), provider=response.provider,
        )
        return AskResult(
            question=question,
            answer=answer,
            grounded=bool(sources),
            confident=raw.confident and bool(sources) and not unverified
            and not raw.no_precedent,
            sources=sources,
            retrieved_count=len(retrieved.items),
            mode=AskMode.ADVICE.value,
            no_precedent=raw.no_precedent,
            unverified_quotes=unverified,
            **meta,
        )

    def _check_quotes(
        self,
        answer: str,
        sources: list[AnswerSource],
        retrieved: RetrievalResult,
    ) -> tuple[list[str], list[AnswerSource]]:
        """Each quoted span must be in a source. One found only in a source
        the model did not cite gets that source cited, so the words a user
        hears as theirs can always be tapped through to."""
        def text_of(item: RetrievedItem) -> str:
            return _normal(" ".join([item.title, item.content, *item.quotes]))

        cited = {s.label for s in sources}
        unverified: list[str] = []
        for quote in quotes_in(answer):
            wanted = _normal(quote)
            holders = [i for i in retrieved.items if wanted in text_of(i)]
            if not holders:
                unverified.append(quote)
            elif not any(i.label in cited for i in holders):
                item = holders[0]
                cited.add(item.label)
                sources.append(self._source(item))
        return unverified, sources

    # --- helpers ----------------------------------------------------------

    async def _preferences(self, user_id: str | None) -> str:
        if self._feedback is None:
            return ""
        return await self._feedback.prompt_block(user_id, FeedbackTarget.ANSWER)

    @staticmethod
    def _parse(
        text: str, model: type[RawAnswer] = RawAnswer
    ) -> tuple[RawAnswer | None, str | None]:
        try:
            payload = json.loads(extract_json_object(text or ""))
        except json.JSONDecodeError as exc:
            return None, f"Response is not valid JSON: {exc}"
        if not isinstance(payload, dict):
            return None, "Response JSON is not an object"
        try:
            return model.model_validate(payload), None
        except PydanticValidationError as exc:
            return None, f"Schema validation failed: {exc.errors()}"

    @staticmethod
    def _resolve_citations(
        raw: RawAnswer, retrieved: RetrievalResult
    ) -> tuple[list[AnswerSource], list[int]]:
        """Map cited numbers back to real sources, dropping invented ones."""
        by_label = {item.label: item for item in retrieved.items}
        sources: list[AnswerSource] = []
        dropped: list[int] = []
        seen: set[int] = set()

        for label in raw.sources:
            if label in seen:
                continue
            seen.add(label)
            item = by_label.get(label)
            if item is None:
                dropped.append(label)
                continue
            sources.append(AskService._source(item))
        return sources, dropped

    @staticmethod
    def _source(item: RetrievedItem) -> AnswerSource:
        return AnswerSource(
            label=item.label,
            kind=item.kind,
            id=item.id,
            session_id=item.session_id,
            title=item.title,
            occurred_at=item.occurred_at,
            quotes=item.quotes[:3],
        )

    @staticmethod
    def _degraded(
        question: str,
        retrieved: RetrievalResult,
        reason: str | None,
        *,
        provider: str = "unknown",
        model: str = "unknown",
    ) -> AskResult:
        """Something went wrong after retrieval succeeded.

        The honest report is that we found material but could not summarise
        it — not that there is nothing. The matched sources are still
        returned so the user can read them.
        """
        return AskResult(
            question=question,
            answer=FOUND_ONLY[language_of(question)],
            grounded=False,
            confident=False,
            sources=[
                AnswerSource(
                    label=item.label,
                    kind=item.kind,
                    id=item.id,
                    session_id=item.session_id,
                    title=item.title,
                    occurred_at=item.occurred_at,
                    quotes=item.quotes[:3],
                )
                for item in retrieved.items
            ],
            retrieved_count=len(retrieved.items),
            provider=provider,
            model=model,
            degraded=True,
            degraded_reason=reason,
        )
