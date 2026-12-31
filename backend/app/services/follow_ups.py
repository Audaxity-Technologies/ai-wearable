"""After a talk, the message you would have had to write.

A conversation ends with "I'll send you the deck on Friday", and then somebody
has to write it down for the other person. This drafts that message and stops:
it becomes a proposed `MESSAGE` action, the user reads and edits it, and their
own phone sends it. There is no sender in this codebase.

## What is checked here rather than trusted to the prompt

1. **The recipient was there, or was named.** Only someone from the analysis
   can be addressed, never the user themselves, and somebody who was merely
   mentioned only over an item that names them.
2. **Every draft points at what was said.** It cites the items it rests on;
   one that cites none is dropped.
3. **No number or weekday appears that was not in those items.** A draft with an invented
   date, time or amount is the kind a person sends without noticing.
4. **The user promises only what is theirs.** A draft may not say "I'll" more
   often than it cites items the user took on. Seen on a real run
   (2026-12-17): a smaller fallback model turned "Rahul will share the
   pricing sheet" into "I'll share it". Where it is unclear who spoke, the
   message says what was agreed without naming who does it.
5. **No "tomorrow".** It may be sent on another day.

A refused draft gets one rewrite, told what was wrong, and is checked again.

If we do not know the user's own name, nothing is drafted: with two names and
no idea which is theirs, half the messages would be addressed to themselves.
"""

from __future__ import annotations

import json
import re

from pydantic import BaseModel, Field, ValidationError

from app.core.logging import get_logger, log_event
from app.core.text import extract_json_object, normalise
from app.core.time_utils import session_now
from app.models.actions import Action, ActionType
from app.models.analysis import (
    ACTIONABLE_ACTS,
    OWNER_GROUP,
    OWNER_SELF,
    OWNER_UNKNOWN,
    AnalysisItem,
    ConversationAnalysis,
    DateResolution,
    SpeechAct,
)
from app.models.domain import ParticipationRole, Session
from app.models.feedback import FeedbackTarget
from app.models.people import Person, is_name
from app.models.users import User
from app.repositories.base import Repository
from app.services.actions import MIN_ACTION_CONFIDENCE, action_dedupe_key
from app.services.attribution import resolve_owner
from app.services.feedback import FeedbackService
from app.services.llm.base import LLMDriver
from app.services.people import PersonService

logger = get_logger(__name__)

#: One talk rarely needs more, and a queue nobody finishes is one nobody reads.
MAX_DRAFTS = 3
MAX_MESSAGE_CHARS = 700

#: What can be worth writing to somebody about. Not suggestions or questions:
#: putting those in writing makes them look agreed.
_WORTH_SENDING = ACTIONABLE_ACTS | {SpeechAct.DECISION}

SYSTEM_PROMPT = """\
You draft short follow-up messages for someone who has just finished a
conversation. They will read each one and send it themselves, usually on
WhatsApp. You write AS them, in the first person, TO one other person.

You return ONLY a JSON object. No prose, no markdown, no code fences.

## What to write

You are given numbered ITEMS from the conversation and the PEOPLE you may
write to. For each person a follow-up would genuinely help, write one message
that puts in writing what was agreed between them: what the user will do, what
the other person said they would do, or what was decided.

Most conversations need one message or none. If an item is the user's private
errand, or nothing here concerns that person, do not write to them. An empty
list is a good answer.

## Rules

1. Use ONLY the items. Add no facts, dates, times, amounts or names that are
   not in them. Write numbers the way the items do. Never mention an
   assistant, a recording or a transcript.
2. WHO TOOK IT ON is given for each item. "you" means the user: write "I'll".
   A name means that person. "unclear" means we do not know who said it: make
   the thing the subject, not a person ("the venue gets booked by Monday"),
   so the sentence is true whoever took it on.
3. Do not tell one person what somebody else said or promised, unless the item
   is about both of them.
4. Cite in "items" the number of every item you used.
5. Two or three short sentences, opening with "Hi" and their first name. No
   subject line, no sign-off, no emoji.
6. Never write "today", "tomorrow" or "kal": the message may be sent on
   another day. Use the weekday given under "when".
7. Write in the language and script of the QUOTES, not of the titles, which
   are always English. If a quote is Hindi in Latin letters, so is the
   message: "Hi Arjun, venue Monday tak book ho jayega."

## Output format

{"messages": [{"to": "Priya", "text": "...", "items": [1]}]}
"""

USER_TEMPLATE = """\
The conversation was on {when}. The user is {user}.

PEOPLE YOU MAY WRITE TO
-----------------------
{people}

ITEMS
-----
{items}

Return the JSON object now.
"""


REWRITE_TEMPLATE = """\

REFUSED
-------
These messages broke a rule. Rewrite each one correctly, or leave it out.
Return the same JSON object, holding only the rewritten messages.
{refused}
"""


class RawDraft(BaseModel):
    to: str = ""
    text: str = ""
    items: list[int] = Field(default_factory=list)


class RawDrafts(BaseModel):
    messages: list[RawDraft] = Field(default_factory=list)


def _numbers(text: str) -> set[int]:
    # `int` reads Devanagari and Arabic digits too, so a Hindi quote's digits
    # support the same number written in Latin ones.
    return {int(token) for token in re.findall(r"\d+", text)}


_WEEKDAY = re.compile(
    r"\b(?:mon|tues|wednes|thurs|fri|satur|sun)day\b", re.IGNORECASE
)


#: "I'll", and the Hindi first-person future (bhejunga, dungi), in both scripts.
_I_WILL = re.compile(
    r"\bI(?:['\u2019]ll| will| shall|['\u2019]m going to)\b"
    r"|\b\w+(?:unga|ungi|oonga|oongi)\b"
    r"|\S+(?:\u0942\u0902\u0917|\u0942\u0901\u0917|\u0909\u0902\u0917|\u0909\u0901\u0917)[\u093e\u0940]",
    re.IGNORECASE,
)

#: Days that mean something else by the time the message is sent.
_RELATIVE_DAY = re.compile(
    r"\b(?:today|tonight|tomorrow|yesterday|kal|aaj|parson)\b"
    r"|(?<!\S)(?:\u0915\u0932|\u0906\u091c|\u092a\u0930\u0938\u094b\u0902)(?!\S)",
    re.IGNORECASE,
)


def _weekdays(text: str) -> set[str]:
    return {day.lower() for day in _WEEKDAY.findall(text)}


def _same(name: str, names: list[str]) -> bool:
    """The automatic tier of `Person.matches`: spacing, doubled letters, or
    one name containing the other. Never mere similarity."""
    return any(
        Person(user_id="", canonical_name=known).matches(name)
        for known in names
        if known.strip()
    )


def _due(item: AnalysisItem) -> str:
    if item.due.resolution is DateResolution.CONFIDENT and item.due.date:
        at = f" at {item.due.time:%H:%M}" if item.due.time else ""
        return f"{item.due.date:%A %d %B}{at}"
    return f'said as "{item.due.raw}", exact date unclear' if item.due.raw else ""


class FollowUpService:
    def __init__(
        self,
        *,
        actions: Repository[Action],
        users: Repository[User],
        sessions: Repository[Session],
        people: PersonService,
        driver: LLMDriver,
        feedback: FeedbackService | None = None,
    ) -> None:
        self._actions = actions
        self._users = users
        self._sessions = sessions
        self._people = people
        self._driver = driver
        self._feedback = feedback

    async def propose(
        self, session: Session, analysis: ConversationAnalysis
    ) -> list[Action]:
        """Draft follow-ups for a finished conversation. Empty on any doubt."""
        items = [
            item
            for item in analysis.items
            if item.act in _WORTH_SENDING and item.confidence >= MIN_ACTION_CONFIDENCE
        ]
        if analysis.degraded or not items:
            return []

        me = await self._my_names(session.user_id)
        if not me:
            return []
        others = self._others(session, analysis, me)
        # "Must send Neha the contract", said alone: nobody else was there
        # and the analysis may list no one, but Neha is somebody they know.
        said = f" {normalise(' '.join(f'{i.title} {i.source_quote}' for i in items))} "
        for person in await self._people.list_people(session.user_id):
            name = person.canonical_name
            if f" {normalise(name)} " in said and not _same(name, [*me, *others]):
                others[name] = False
        if not others:
            return []

        existing = await self._messages(session.user_id)
        if any(a.source_session_id == session.id for a in existing):
            return []  # Analysed again; it was drafted the first time.

        owners = [self._owner(item, analysis, session, me) for item in items]
        prompt = await self._prompt(session, items, owners, others, me)
        taken = {a.dedupe_key for a in existing}
        proposed: dict[str, Action] = {}
        refused: list[tuple[RawDraft, str]] = []
        for attempt in range(2):
            ask = prompt
            if attempt:
                ask += REWRITE_TEMPLATE.format(
                    refused="\n".join(f"- {d.model_dump_json()}: {why}" for d, why in refused)
                )
            drafts, provider = await self._ask(ask, session.id)
            refused = []
            for draft in drafts:
                name = next((n for n in others if _same(draft.to, [n])), None)
                if name is None or name in proposed:
                    continue
                numbers = [n for n in dict.fromkeys(draft.items) if 1 <= n <= len(items)]
                cited = [items[n - 1] for n in numbers]
                mine = sum(owners[n - 1] == "you" for n in numbers)
                if problem := self._problem(
                    draft.text, name, cited, mine=mine, present=others[name]
                ):
                    refused.append((draft, problem))
                    continue
                key = action_dedupe_key(ActionType.MESSAGE, cited[0].title, name)
                if key not in taken and len(proposed) < MAX_DRAFTS:
                    proposed[name] = self._build(
                        session, name, draft.text.strip(), cited, key
                    )
            if not refused:
                break

        # The model call took seconds. A conversation deleted meanwhile must
        # not come back as a message quoting it.
        if proposed and await self._sessions.get(session.id) is None:
            return []
        # Nor may "see you at four" join a message, written meanwhile, that
        # asks to move the four o'clock. Seen on a phone, 2026-12-31.
        if any(a.source_session_id == session.id for a in await self._messages(session.user_id)):
            return []
        for action in proposed.values():
            await self._actions.put(action)
        log_event(
            logger,
            "follow_ups.drafted",
            session_id=session.id,
            drafted=len(proposed),
            refused=[why for _, why in refused],
            provider=provider,
        )
        return list(proposed.values())

    async def _messages(self, user_id: str) -> list[Action]:
        return [
            a for a in await self._actions.list(user_id=user_id) if a.type is ActionType.MESSAGE
        ]

    async def _ask(self, prompt: str, session_id: str) -> tuple[list[RawDraft], str]:
        response = await self._driver.complete_json(system=SYSTEM_PROMPT, user=prompt)
        try:
            raw = RawDrafts.model_validate(
                json.loads(extract_json_object(response.text or ""))
            )
        except (json.JSONDecodeError, ValidationError) as exc:
            log_event(
                logger,
                "follow_ups.unparseable",
                session_id=session_id,
                reason=str(exc)[:200],
            )
            return [], response.provider
        return raw.messages, response.provider

    # --- who --------------------------------------------------------------

    async def _my_names(self, user_id: str) -> list[str]:
        user = await self._users.get(user_id)
        names = [user.display_name.strip()] if user else []
        names += await self._people.self_names(user_id)
        return [name for name in names if name]

    @staticmethod
    def _others(
        session: Session, analysis: ConversationAnalysis, me: list[str]
    ) -> dict[str, bool]:
        """Everyone but the user -> whether they were there. What the user
        said about who was there comes first."""
        people = [
            (p.name, p.role is ParticipationRole.SPOKE)
            for p in session.participants
            if p.role is not ParticipationRole.SELF
        ] + [(p.name, p.speaking) for p in analysis.participants]
        found: dict[str, bool] = {}
        for name, present in people:
            if is_name(name) and not _same(name, [*me, *found]):
                found[name] = present
        return found

    @staticmethod
    def _owner(
        item: AnalysisItem,
        analysis: ConversationAnalysis,
        session: Session,
        me: list[str],
    ) -> str:
        owner, _, _ = resolve_owner(item, analysis, session, user_name=me[0])
        if owner == OWNER_GROUP:
            return "both of you together"
        if owner == OWNER_UNKNOWN:
            return "unclear"
        return "you" if owner == OWNER_SELF or _same(owner, me) else owner

    # --- what -------------------------------------------------------------

    async def _prompt(
        self,
        session: Session,
        items: list[AnalysisItem],
        owners: list[str],
        others: dict[str, bool],
        me: list[str],
    ) -> str:
        blocks: list[str] = []
        for number, (item, owner) in enumerate(zip(items, owners, strict=True), 1):
            lines = [
                f"[{number}] ({item.act.value}) {item.title}",
                f"    who took it on: {owner}",
            ]
            if due := _due(item):
                lines.append(f"    when: {due}")
            lines.append(f'    quote: "{item.source_quote}"')
            blocks.append("\n".join(lines))

        prompt = USER_TEMPLATE.format(
            when=f"{session_now(session.started_at, session.tz):%A %d %B}",
            user=me[0],
            people="\n".join(
                f"- {name} ({'was there' if present else 'only mentioned'})"
                for name, present in others.items()
            ),
            items="\n".join(blocks),
        )
        if self._feedback is not None:
            prompt += await self._feedback.prompt_block(
                session.user_id, FeedbackTarget.DRAFT
            )
        return prompt

    @staticmethod
    def _problem(
        text: str,
        name: str,
        cited: list[AnalysisItem],
        *,
        mine: int,
        present: bool,
    ) -> str | None:
        """Why a draft cannot be shown, or None. Said to the model as is."""
        if not cited:
            return "cites nothing"
        if not text.strip() or len(text) > MAX_MESSAGE_CHARS:
            return "length"
        supported = " ".join(
            f"{i.title} {i.source_quote} {i.owner} {_due(i)}" for i in cited
        )
        if not present and normalise(name) not in normalise(supported):
            return "only mentioned, and not in what it cites"
        allowed = _numbers(supported)
        # "17:00" in an item supports "5 pm" in a message.
        allowed |= {
            int(hour) % 12 or 12
            for hour in re.findall(r"\b(\d{1,2}):\d{2}\b", supported)
        }
        if _numbers(text) - allowed:
            return "a number nobody said"
        if _weekdays(text) - _weekdays(supported):
            return "a day nobody said"
        if _RELATIVE_DAY.search(text):
            return "says today or tomorrow; use the weekday given under 'when'"
        if len(_I_WILL.findall(text)) > mine:
            return (
                "says the user will do something that is not marked 'you'; say who "
                "will, or if unclear make the thing the subject"
            )
        return None

    @staticmethod
    def _build(
        session: Session, name: str, text: str, cited: list[AnalysisItem], key: str
    ) -> Action:
        return Action(
            user_id=session.user_id,
            type=ActionType.MESSAGE,
            title=f"Message to {name}",
            reason=f"To put in writing: {'; '.join(i.title for i in cited)}.",
            payload={"to": name, "message": text, "tz": session.tz},
            source_session_id=session.id,
            source_quote=cited[0].source_quote,
            project=cited[0].project,
            dedupe_key=key,
        )
