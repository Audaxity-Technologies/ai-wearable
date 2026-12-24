"""Questions about one conversation: "what were the open questions?",
"help me prep a follow-up", "draft the follow-up email".

The general Ask searches everything the user ever said and cites what it
finds. This is narrower on purpose: the user is looking at one recording and
wants to work with it, so the whole transcript and its notes go to the model
and nothing else does. The model is told to stay inside it - a follow-up
email that invents a figure the meeting never mentioned is worse than none.

Nothing is stored. A draft is text for the user to copy, edit and send from
their own app; this never sends anything.
"""

from __future__ import annotations

import json
from collections.abc import Sequence

from pydantic import BaseModel

from app.core.logging import get_logger, log_event
from app.core.time_utils import utc_now, zone_of
from app.core.text import normalise
from app.models.analysis import ConversationAnalysis, SpeechAct
from app.models.domain import Session
from app.models.people import is_name
from app.services.llm.base import LLMDriver

logger = get_logger(__name__)

#: About 45 minutes of speech. Longer conversations keep their start and end,
#: which is where agendas and wrap-ups are.
MAX_TRANSCRIPT_CHARS = 40_000

#: Offered when nothing is known about the conversation yet. Any other
#: question works too; see `suggest`.
SUGGESTED = (
    "What were the open questions?",
    "What did we decide?",
    "Help me prep a follow-up.",
    "Draft a follow-up email based on what was discussed.",
)

#: A lecture has nobody to follow up with; it has something to learn.
SUGGESTED_LEARNING = (
    "Quiz me on this.",
    "Explain the main ideas simply.",
    "What should I revise first?",
    "What was left unclear?",
)

#: More than this is a menu, and nobody reads a menu after a meeting.
MAX_SUGGESTED = 5


def suggest(
    analysis: ConversationAnalysis | None, *, self_names: Sequence[str] = ()
) -> list[str]:
    """One-tap prompts that fit this conversation.

    Chosen from what the analysis already found, with no model call: opening
    a conversation should not cost anything or wait for anything. A prompt is
    offered only when there is something to answer it with, so "What did we
    decide?" never leads to "nothing was decided".
    """
    if analysis is None or analysis.degraded:
        return list(SUGGESTED)
    if analysis.kind == "learning":
        return list(SUGGESTED_LEARNING)

    acts = {item.act for item in analysis.items}
    mine = {normalise(name) for name in self_names if name}
    # First names count as the user too: "Manan" is "Manan Dudeja".
    mine |= {name.split()[0] for name in mine if name.split()}
    others = [
        person.name
        for person in analysis.participants
        if person.speaking and is_name(person.name) and normalise(person.name) not in mine
    ]

    prompts: list[str] = []
    if len(others) == 1:
        prompts.append(f"Draft a WhatsApp message to {others[0]}.")
    prompts.append("Draft a follow-up email based on what was discussed.")
    if SpeechAct.DECISION in acts:
        prompts.append("What did we decide?")
    prompts.append("What were the open questions?")
    if len(others) == 1:
        prompts.append(f"Help me prepare for my next talk with {others[0]}.")
    else:
        prompts.append("Help me prep a follow-up.")
    if analysis.kind == "meeting":
        prompts.append("What could I have done better?")
    return prompts[:MAX_SUGGESTED]

SYSTEM = """You help the user work with ONE recorded conversation of theirs.

Use only the transcript and notes given. Never add facts, names, numbers or
dates that are not in them. If the conversation does not contain what is
asked, say so plainly in one sentence.

Lines may start with a voice tag: [You] is the user; [Name] is that person;
[Someone else] and [Speaker 1] are other voices, never the user. Untagged lines have an unknown speaker.

- Questions: answer in a few short sentences or a short list.
- Drafts (email, message): write the draft itself, ready to send, in the
  user's voice, addressed to the other person if the conversation names one.
  Keep it brief. No placeholders other than [Name] when nobody is named.
- Prep: the points to raise, open items, and anything promised, as a list.
- Coaching ("what could I have done better?", "improve my pitch"): two or
  three specific suggestions, each tied to a moment in the transcript. Judge
  only what the transcript shows; if you cannot tell which lines are the
  user's, say so.
- Quizzes: five short questions, then the answers, all from the transcript.

Reply in the language the question is asked in (Hinglish if it is in
Hinglish). Return a JSON object: {"answer": "..."}"""

USER = """Today is {today} ({tz}).

CONVERSATION: {title}
Started: {started}

NOTES
{notes}

TRANSCRIPT
----------
{transcript}
----------

QUESTION: {question}

Return the JSON object now."""


class ConversationAnswer(BaseModel):
    question: str
    answer: str
    provider: str = "unknown"
    #: False when the model could not be reached; `answer` then says so.
    ok: bool = True


def _clip(transcript: str) -> str:
    if len(transcript) <= MAX_TRANSCRIPT_CHARS:
        return transcript
    half = MAX_TRANSCRIPT_CHARS // 2
    return f"{transcript[:half]}\n[... middle of the conversation omitted ...]\n{transcript[-half:]}"


def _notes(analysis: ConversationAnalysis | None) -> str:
    if analysis is None:
        return "(none)"
    lines = []
    if analysis.summary:
        lines.append(f"Summary: {analysis.summary}")
    for item in analysis.items:
        due = f" (due {item.due.date.isoformat()})" if item.due.date else ""
        lines.append(f"- {item.act.value}: {item.title}; owner {item.owner}{due}")
    return "\n".join(lines) or "(none)"


class ConversationAskService:
    def __init__(self, *, driver: LLMDriver) -> None:
        self._driver = driver

    async def ask(
        self,
        session: Session,
        analysis: ConversationAnalysis | None,
        question: str,
    ) -> ConversationAnswer:
        question = question.strip()
        transcript = (session.transcript or "").strip()
        if not transcript:
            return ConversationAnswer(
                question=question,
                answer="There is no transcript for this conversation yet.",
                ok=False,
            )
        now = utc_now().astimezone(zone_of(session.tz))
        prompt = USER.format(
            today=now.date().isoformat(),
            tz=session.tz,
            title=(analysis.title if analysis and analysis.title else session.title)
            or "Untitled",
            started=session.started_at.astimezone(zone_of(session.tz)).strftime(
                "%A %d %B %Y, %H:%M"
            ),
            notes=_notes(analysis),
            transcript=_clip(transcript),
            question=question,
        )
        try:
            # A little warmth for drafts; still no invention allowed.
            response = await self._driver.complete_json(
                system=SYSTEM, user=prompt, temperature=0.3, seed=None
            )
            answer = str(json.loads(response.text).get("answer") or "").strip()
        except Exception as exc:  # noqa: BLE001 - an outage is said, not hidden
            log_event(logger, "conversation_ask.failed", reason=type(exc).__name__)
            return ConversationAnswer(
                question=question,
                answer="Could not reach the assistant just now. Try again in a moment.",
                ok=False,
            )
        log_event(logger, "conversation_ask.answered", provider=response.provider)
        return ConversationAnswer(
            question=question,
            answer=answer or "The conversation does not say.",
            provider=response.provider,
        )
