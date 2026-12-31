""" "Could we do half past five instead?", written for the user to send.

When a new plan lands on an old one, the way out is often a message to the
other person. This writes it and stops, like every other draft here: it waits
in Approvals, the user changes what they like, and their own phone sends it.

No model. The words are fixed, and every day and hour in them comes from the
item or from the times the user was shown. It says there is something else then
and never what: that is nobody else's business. Days are written out in full,
because "tomorrow" is wrong by the time it is read.
"""

from __future__ import annotations

import datetime as dt

from app.core.errors import NotFoundError, ValidationError
from app.core.logging import get_logger, log_event
from app.core.text import normalise
from app.models.actions import Action, ActionStatus, ActionType
from app.models.analysis import ConversationAnalysis
from app.models.domain import ParticipationRole, Session
from app.models.people import Person, is_name
from app.models.tasks import Task
from app.models.users import User
from app.repositories.base import Repository
from app.services.actions import action_dedupe_key
from app.services.people import PersonService
from app.services.query import Language, language_of

logger = get_logger(__name__)

When = tuple[dt.date, dt.time]

_HINDI_DAYS = ("सोमवार", "मंगलवार", "बुधवार", "गुरुवार", "शुक्रवार", "शनिवार", "रविवार")
_HINDI_MONTHS = (
    "जनवरी", "फ़रवरी", "मार्च", "अप्रैल", "मई", "जून",
    "जुलाई", "अगस्त", "सितंबर", "अक्टूबर", "नवंबर", "दिसंबर",
)


def _day(day: dt.date, language: Language) -> str:
    if language is Language.HINDI:
        return f"{_HINDI_DAYS[day.weekday()]} {day.day} {_HINDI_MONTHS[day.month - 1]}"
    return f"{day:%A} {day.day} {day:%B}"


def _clock(at: dt.time, language: Language) -> str:
    said = f"{at.hour % 12 or 12}:{at.minute:02d}"
    if language is Language.HINDI:
        part = "सुबह" if at.hour < 12 else "दोपहर" if at.hour < 16 else "शाम" if at.hour < 20 else "रात"
        return f"{part} {said} बजे"
    return f"{said} {'am' if at.hour < 12 else 'pm'}"


def write(name: str, was: When, times: list[When], language: Language) -> str:
    hello = f"Hi {name.split()[0]}," if name else "Hi,"
    day, clock = _day(was[0], language), _clock(was[1], language)

    def option(when: When) -> str:
        same = when[0] == was[0]
        at = _clock(when[1], language)
        if language is Language.HINDI:
            return f"उसी दिन {at}" if same else f"{_day(when[0], language)} को {at}"
        if language is Language.HINGLISH:
            return f"usi din {at}" if same else f"{_day(when[0], language)} ko {at}"
        return f"{at} that day" if same else f"{_day(when[0], language)} at {at}"

    options = [option(when) for when in times]
    if language is Language.HINDI:
        return f"{hello} {day} को {clock} मेरा कुछ और तय है। क्या हम {' या '.join(options)} कर सकते हैं?"
    if language is Language.HINGLISH:
        return f"{hello} {day} ko {clock} par mera kuch aur hai. Kya hum {' ya '.join(options)} par kar sakte hain?"
    return f"{hello} I have something else on {day} at {clock}. Could we do {', or '.join(options)}?"


class AnotherTimeService:
    def __init__(
        self,
        *,
        actions: Repository[Action],
        tasks: Repository[Task],
        sessions: Repository[Session],
        analyses: Repository[ConversationAnalysis],
        users: Repository[User],
        people: PersonService,
    ) -> None:
        self._users = users
        self._actions = actions
        self._tasks = tasks
        self._sessions = sessions
        self._analyses = analyses
        self._people = people

    async def draft(
        self,
        user_id: str,
        *,
        times: list[When],
        action_id: str | None = None,
        task_id: str | None = None,
    ) -> Action:
        """Moves nothing: until the other person agrees, the plan stands."""
        item: Action | Task | None
        if action_id is not None:
            item = await self._actions.get(action_id)
        else:
            item = await self._tasks.get(task_id or "")
        if item is None or item.user_id != user_id:
            raise NotFoundError("That is no longer there.")
        was = self._when(item)
        if was is None:
            raise ValidationError("It has no day and time to change yet.")
        times = [when for when in dict.fromkeys(times) if when != was]
        if not times:
            raise ValidationError("Give another time to suggest.")

        if isinstance(item, Action):
            session_id, quote, root = item.source_session_id, item.source_quote, item.task_id or item.id
        else:
            session_id = item.source_session_ids[-1] if item.source_session_ids else ""
            quote, root = (item.source_quotes[-1] if item.source_quotes else ""), item.id
        name = await self._who(user_id, session_id, f"{item.title} {quote}")
        message = write(name, was, times, language_of(quote) if quote else Language.ENGLISH)
        payload = {"message": message, "tz": item.payload.get("tz", "UTC") if isinstance(item, Action) else item.tz}
        if name:
            payload["to"] = name

        reason = f"You asked for this: “{item.title}” overlaps something else."
        key = f"another-time:{root}:{was[0].isoformat()}T{was[1]:%H:%M}"
        open_ones = [
            a for a in await self._actions.list(user_id=user_id)
            if a.type is ActionType.MESSAGE and a.status is ActionStatus.PROPOSED
        ]
        waiting = next((a for a in open_ones if a.dedupe_key == key), None)
        if waiting is None and name:
            # The follow-up saying "see you at four" becomes this one: two
            # messages that disagree is worse than none. Only when it is about
            # nothing else, and not once the user has made it theirs.
            follow_up = action_dedupe_key(ActionType.MESSAGE, item.title, name)
            waiting = next(
                (
                    a for a in open_ones
                    if a.dedupe_key == follow_up and not a.edited
                    and a.source_session_id == session_id
                    and a.reason == f"To put in writing: {item.title}."
                ),
                None,
            )
        if waiting is not None:
            if waiting.edited:
                return waiting  # Their words now.
            waiting.payload, waiting.dedupe_key, waiting.reason = payload, key, reason
            waiting.touch()
            return await self._actions.put(waiting)
        log_event(logger, "another_time.drafted", user_id=user_id, named=bool(name))
        return await self._actions.put(
            Action(
                user_id=user_id,
                type=ActionType.MESSAGE,
                title=f"Message to {name}" if name else "Message to suggest another time",
                reason=reason,
                payload=payload,
                source_session_id=session_id,
                source_quote=quote,
                project=item.project,
                dedupe_key=key,
            )
        )

    @staticmethod
    def _when(item: Action | Task) -> When | None:
        if isinstance(item, Task):
            return (item.due_date, item.due_time) if item.due_date and item.due_time else None
        try:
            return (
                dt.date.fromisoformat(item.payload["date"]),
                dt.time.fromisoformat(item.payload["time"]),
            )
        except (KeyError, ValueError):
            return None

    async def _who(self, user_id: str, session_id: str, said: str) -> str:
        """The one person it can be for, or nobody. Two is a guess."""
        user = await self._users.get(user_id)
        me = [user.display_name] if user else []
        me = [n for n in (*me, *await self._people.self_names(user_id)) if n.strip()]

        def fresh(name: str, known: list[str]) -> bool:
            return is_name(name) and not any(
                Person(user_id="", canonical_name=k).matches(name) for k in known
            )

        there: list[str] = []
        listed: list[str] = []
        if session := (await self._sessions.get(session_id) if session_id else None):
            found = [
                (p.name, p.role is ParticipationRole.SPOKE)
                for p in session.participants
                if p.role is not ParticipationRole.SELF
            ]
            if analysis := await self._analyses.get(session_id):
                found += [(p.name, p.speaking) for p in analysis.participants]
            for name, present in found:
                if fresh(name, [*me, *listed]):
                    listed.append(name)
                    if present:
                        there.append(name)
        for person in await self._people.list_people(user_id):
            if fresh(person.canonical_name, [*me, *listed]):
                listed.append(person.canonical_name)
        words = f" {normalise(said)} "
        named = [name for name in listed if f" {normalise(name)} " in words]
        if len(named) == 1:
            return named[0]
        return there[0] if not named and len(there) == 1 else ""
