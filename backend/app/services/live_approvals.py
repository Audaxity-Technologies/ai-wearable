"""Deciding what is waiting, out loud.

The model holds the conversation. This holds the decisions. The model may
ask for something to be read out and may say "they agreed", and code here
checks that against what was actually said, by whom and when:

 1. the item was read out, title, day and hour, and not talked over
 2. the user spoke after that
 3. their own transcribed words are a plain yes (`services/consent.py`)
 4. the voice was not somebody else's, and was lately the owner's
 5. the item is still what was read
 6. it was read in the last minute, and this yes has not been used already

If one of 1, 2, 3, 5 or 6 is missing the model is told to ask again. If it is
4, or asking again did not help, a card with Yes and No is left on the screen.
Silence, a closed app and a dropped line all come to nothing, because nothing
here happens on a timer.

Anything another person would receive is never sent from here at all.
"""

from __future__ import annotations

import asyncio
import datetime as dt
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from app.core.errors import AudaxityError
from app.core.ids import new_id
from app.core.logging import get_logger, log_event
from app.core.time_utils import utc_now, zone_of
from app.models.actions import Action, ActionStatus, ActionType
from app.models.dto import ActionResponse
from app.models.tasks import Task, TaskStatus
from app.models.users import User
from app.services.approval import ApprovalService
from app.services.consent import Said, was_read_out, what_they_said
from app.services.tasks import TaskService
from app.services.voice.watch import VoiceWatch

logger = get_logger(__name__)

#: "Yes to all" covers what was just read. More than this at once is a list
#: nobody is really listening to.
MOST_AT_ONCE = 3
MOST_LISTED = 8
OFFER_SECONDS = 60.0
#: Their words are written down a moment after the model has acted on them.
WORDS_LATE_SECONDS = 3.0
#: Talked over in the last breath of the question is an answer, not a cut.
NEARLY_ALL = 0.85
#: A task without an hour rings at nine; the app's own rule (`carryOut.ts`).
MORNING = dt.time(9)

#: Reach another person, so only their own finger sends them.
FINGER_ONLY = frozenset({ActionType.MESSAGE, ActionType.EMAIL_DRAFT})

APPROVE, REMOVE, DONE = "approve", "remove", "done"

Send = Callable[[dict[str, Any]], Awaitable[None]]


def say_time(time: dt.time) -> str:
    hour = time.hour % 12 or 12
    clock = f"{hour}:{time.minute:02d}" if time.minute else str(hour)
    part = (
        "in the morning" if time.hour < 12
        else "in the afternoon" if time.hour < 17
        else "in the evening" if time.hour < 21
        else "at night"
    )
    return f"{clock} {part}"


def say_day(day: dt.date, today: dt.date) -> str:
    named = f"{day:%A} {day.day} {day:%B}"
    if day == today:
        return f"today, {named}"
    if day == today + dt.timedelta(days=1):
        return f"tomorrow, {named}"
    return named


@dataclass
class Change:
    """Asked for aloud, and not made until they say yes to it."""

    title: str | None = None
    date: dt.date | None = None
    time: dt.time | None = None

    def __bool__(self) -> bool:
        return any((self.title, self.date, self.time))


@dataclass
class Item:
    id: str
    title: str
    date: dt.date | None
    time: dt.time | None
    #: What it was when it was read. If this has moved, the yes was to
    #: something else.
    print: tuple[Any, ...]
    change: Change = field(default_factory=Change)


@dataclass
class Offer:
    decision: str
    items: list[Item]
    question: str
    #: Sent to the screen, and sent back by a tap.
    id: str = field(default_factory=new_id)
    read_at: float | None = None
    #: Which of Audaxity's sentences that was.
    read_in: int | None = None
    heard: str = ""
    #: They have been asked once to say a little more, to tell the voice by.
    asked_for_more: bool = False


def _print(row: Action | Task) -> tuple[Any, ...]:
    if isinstance(row, Action):
        return (row.title, row.type, row.status, tuple(sorted(row.payload.items())))
    return (row.title, row.status, row.due_date, row.due_time)


def _day_and_time(action: Action) -> tuple[dt.date | None, dt.time | None]:
    try:
        day = dt.date.fromisoformat(action.payload["date"])
    except (KeyError, ValueError):
        return None, None
    try:
        return day, dt.time.fromisoformat(action.payload["time"])
    except (KeyError, ValueError):
        return day, None


class SpokenApprovals:
    """One talk's worth. Told everything that is said; asked before acting."""

    def __init__(
        self,
        *,
        user: User,
        approvals: ApprovalService,
        tasks: TaskService,
        watch: VoiceWatch | None,
        send: Send,
        clock: Callable[[], float],
        look: Callable[[dict[str, Any]], Awaitable[dict[str, str] | None]] | None = None,
    ) -> None:
        #: Asks the phone what is on at a time, to say so before they agree.
        self._look = look
        self._user = user
        self._approvals = approvals
        self._tasks = tasks
        self._watch = watch
        self._send = send
        self._clock = clock
        self._numbers: dict[str, str] = {}
        self.offer: Offer | None = None
        self._asked_again = 0
        self._words = asyncio.Event()
        self._busy = asyncio.Lock()
        # How far through Audaxity's current sentence the speaker has got.
        self._spoken = ""
        self._audio_seconds = 0.0
        self._audio_from: float | None = None
        #: Made by the model; said by the speaker may be seconds later.
        self._all_said = False
        self._over = False
        self._sentence = 0

    # --- what is being said -----------------------------------------------

    @property
    def playing(self) -> bool:
        """Audaxity's own voice is, or has just been, coming out."""
        return self._audio_from is not None and self._clock() < self._ends_at + 0.3

    @property
    def _ends_at(self) -> float:
        return (self._audio_from or 0.0) + self._audio_seconds

    def _played(self) -> float:
        """How much of the current sentence the speaker has got through."""
        if self._audio_from is None or not self._audio_seconds:
            return 0.0
        return (self._clock() - self._audio_from) / self._audio_seconds

    def _new_sentence_if_due(self) -> None:
        if self._over:
            self._over = self._all_said = False
            self._spoken, self._audio_seconds, self._audio_from = "", 0.0, None
            self._sentence += 1

    def model_said(self, text: str) -> None:
        self._new_sentence_if_due()
        self._spoken += text

    def model_audio(self, seconds: float) -> None:
        self._new_sentence_if_due()
        now = self._clock()
        if self._audio_from is None:
            self._audio_from = now
        elif now > self._ends_at:
            # A gap in delivery: the speaker ran dry and starts again now.
            self._audio_from = now - self._audio_seconds
        self._audio_seconds += seconds

    def model_finished_making_it(self) -> None:
        self._all_said = True

    def model_done(self) -> None:
        self._all_said = self._over = True
        self._mark_read()

    def interrupted(self) -> None:
        offer, played = self.offer, self._played()
        if offer is not None:
            if played >= NEARLY_ALL and self._all_said:
                self._mark_read()
            elif offer.read_in == self._sentence:
                # It was all made, and then cut off before it was heard.
                offer.read_at = offer.read_in = None
        self._over = True
        self._audio_from, self._audio_seconds = None, 0.0

    def _mark_read(self) -> None:
        offer = self.offer
        if offer is None or offer.read_at is not None or not self._was_read(offer):
            return
        offer.read_at = max(self._clock(), self._ends_at)
        offer.read_in, offer.heard = self._sentence, ""
        self._words.clear()

    def _was_read(self, offer: Offer) -> bool:
        today = self._today()
        return all(
            was_read_out(
                self._spoken, title=item.title, date=item.date, time=item.time, today=today
            )
            for item in offer.items
        )

    def user_said(self, text: str) -> None:
        if self._all_said and self._played() >= NEARLY_ALL:
            self._mark_read()  # They answered on its last word.
        if self.offer is not None and self.offer.read_at is not None:
            self.offer.heard += text
            self._words.set()

    def _today(self) -> dt.date:
        return utc_now().astimezone(zone_of(self._user.tz)).date()

    # --- the free part: listing --------------------------------------------

    async def waiting(self) -> dict[str, Any]:
        rows = await self._approvals.list_pending(user_id=self._user.id)
        if not rows:
            return {"result": "Nothing is waiting."}
        self._numbers = {str(n): row.id for n, row in enumerate(rows[:MOST_LISTED], 1)}
        return {
            "total": len(rows),
            "items": [self._describe(n, row) for n, row in enumerate(rows[:MOST_LISTED], 1)],
        }

    def _describe(self, number: int, action: Action) -> dict[str, Any]:
        day, time = _day_and_time(action)
        out: dict[str, Any] = {
            "number": number,
            "what": action.title,
            "when": self._when(day, time) or action.payload.get("due_raw") or "no date",
            "why": action.reason,
        }
        if action.source_quote:
            out["what_was_said"] = action.source_quote[:300]
        if action.type in FINGER_ONLY:
            out["to"] = action.payload.get("to", "")
            out["draft"] = action.payload.get("message", "")[:600]
            out["note"] = "Only they can send this, from Approvals. It can be removed by voice."
        elif action.needs_clarification:
            out["note"] = "The day was not clear. Ask which day before reading it out."
        return out

    def _when(self, day: dt.date | None, time: dt.time | None) -> str:
        if day is None:
            return ""
        return f"{say_day(day, self._today())} at {say_time(time or MORNING)}"

    # --- reading back ------------------------------------------------------

    async def read_back(self, args: dict[str, Any]) -> dict[str, Any]:
        """The exact words to say, and from now on what a yes would mean."""
        decision = str(args.get("decision") or APPROVE)
        if decision not in (APPROVE, REMOVE):
            return {"error": "The decision is approve or remove."}
        numbers = [str(int(n)) for n in args.get("numbers") or [] if str(n).split(".")[0].isdigit()]
        if not numbers:
            return {"error": "Say which numbers, from list_waiting."}
        if len(numbers) > MOST_AT_ONCE:
            return {"error": f"At most {MOST_AT_ONCE} at once. Take the first {MOST_AT_ONCE}."}
        if missing := [n for n in numbers if n not in self._numbers]:
            return {"error": f"There is no number {missing[0]}. Call list_waiting again."}
        try:
            change = self._change(args)
        except ValueError:
            return {"error": "The date must be YYYY-MM-DD and the time HH:MM, 24-hour."}
        if change and (len(numbers) > 1 or decision != APPROVE):
            return {"error": "Change one item at a time, and then approve it."}
        rows = [
            await self._approvals.get(self._numbers[n], user_id=self._user.id)
            for n in dict.fromkeys(numbers)
        ]
        return await self.offer_actions(rows, decision, change)

    @staticmethod
    def _change(args: dict[str, Any]) -> Change:
        return Change(
            title=str(args.get("new_title") or "").strip()[:200] or None,
            date=dt.date.fromisoformat(str(args["new_date"])) if args.get("new_date") else None,
            time=dt.time.fromisoformat(str(args["new_time"])) if args.get("new_time") else None,
        )

    async def offer_actions(
        self, rows: list[Action], decision: str = APPROVE, change: Change | None = None
    ) -> dict[str, Any]:
        change = change or Change()
        items = []
        for row in rows:
            if row.status is not ActionStatus.PROPOSED:
                return {"error": f"'{row.title}' has already been decided."}
            day, time = _day_and_time(row)
            if change.date and change.time is None and row.needs_clarification:
                time = None
            day, time = change.date or day, change.time or time
            title = change.title or row.title
            if decision == APPROVE:
                if row.type in FINGER_ONLY:
                    return {
                        "error": "This goes to another person, so only they can send it: "
                        "it is ready in Approvals. Tell them that."
                    }
                if row.type is not ActionType.TASK and day is None:
                    return {"error": f"'{title}' has no day yet. Ask which day and time."}
                if row.needs_clarification and change.date is None:
                    return {"error": f"The day of '{title}' was not clear. Ask which day."}
                if day is not None and self._passed(day, time):
                    return {"error": f"The time of '{title}' has passed. Ask for a new one."}
                items.append(Item(row.id, title, day, time, _print(row), change))
            else:
                # Removing is about which one it is, not about when.
                items.append(Item(row.id, title, None, None, _print(row)))
        # Before it becomes the question: from then on a yes would count.
        clash = await self._in_the_way(items) if decision == APPROVE else {}
        return {**await self._put(decision, items, rows), **clash}

    async def _in_the_way(self, items: list[Item]) -> dict[str, str]:
        """What to say first when the hour is taken. Told, never enforced."""
        out: dict[str, str] = {}
        timed = [i for i in items if i.date and i.time]
        if self._look is None or not timed:
            return out
        found = await asyncio.gather(
            *(
                self._look(
                    {
                        "date": i.date.isoformat(),
                        "days": 1,
                        "time": i.time.strftime("%H:%M"),
                        "minutes": None,
                        "title": i.title,
                    }
                )
                for i in timed
            )
        )
        taken = [
            (item, answer) for item, answer in zip(timed, found, strict=True)
            if answer and answer.get("overlaps")
        ]
        if not taken:
            return out
        # Without the hour in it: the question itself has to be what says that.
        out["say_first"] = " ".join(
            f"{f'{item.title} overlaps' if len(items) > 1 else 'That overlaps'} {answer['overlaps']}."
            for item, answer in taken
        )
        if len(taken) == 1 and taken[0][1].get("other"):
            out["if_they_want_another_time"] = taken[0][1]["other"]
        return out

    def _passed(self, day: dt.date, time: dt.time | None) -> bool:
        zone = zone_of(self._user.tz)
        at = dt.datetime.combine(day, time or MORNING, tzinfo=zone)
        return at <= utc_now().astimezone(zone)

    async def offer_done(self, task: Task) -> dict[str, Any]:
        item = Item(task.id, task.title, None, None, _print(task))
        return await self._put(DONE, [item], [])

    async def _put(
        self, decision: str, items: list[Item], rows: list[Action]
    ) -> dict[str, Any]:
        self.offer = Offer(decision, items, self._question(decision, items, rows))
        self._asked_again = 0
        # What was being said until now was not this.
        self._spoken = ""
        # Who asked for this? Looked at now, while it is being read out.
        if self._watch is not None:
            self._watch.look_now()
        await self._show("ask")
        return {
            "say_exactly": self.offer.question,
            "rules": (
                "Say this now, the title, day and time in full. You may say it in the language "
                "they are speaking, but keep the title's own words. If there is a say_first, "
                "say that before it, in the same breath. Then stop and wait. When "
                "they answer, call their_answer. Nothing has been done yet."
            ),
        }

    def _question(self, decision: str, items: list[Item], rows: list[Action]) -> str:
        if decision == DONE:
            return f"Mark as done: {items[0].title}. Is that right?"
        if decision == REMOVE:
            titles = "; ".join(i.title for i in items)
            return f"Remove for good: {titles}. Should I remove {_it(items)}?"
        said = []
        for item, row in zip(items, rows, strict=True):
            when = self._when(item.date, item.time)
            if row.payload.get("kind") == "reschedule":
                said.append(f"Move {item.title} to {when}")
            else:
                said.append(f"{when[:1].upper()}{when[1:]}: {item.title}" if when else item.title)
        # A yes to this also settles whose it is, so it has to be asked.
        doubt = any(row.reason.endswith("Is it yours?") for row in rows)
        yours = f"{'Is it' if len(items) == 1 else 'Are they'} yours, and should I set"
        return f"{'. '.join(said)}. {yours if doubt else 'Should I set'} {_it(items)}?"

    # --- the answer --------------------------------------------------------

    async def answer(self, args: dict[str, Any]) -> dict[str, Any]:
        """The model thinks they have answered. See whether they have."""
        async with self._busy:
            offer = self.offer
            if offer is None:
                return {"error": "Nothing has been read out to agree to. Call read_back first."}
            meant = str(args.get("meant") or "")
            if meant in ("later", "no"):
                self.offer = None
                await self._show("gone", offer)
                return {"result": "Left waiting in Approvals. Nothing was changed."}
            if offer.read_at is None:
                return await self._again("It was not read out in full, or they talked over it.")
            if self._clock() - offer.read_at > OFFER_SECONDS:
                return await self._again("That was over a minute ago.")
            if not offer.heard.strip():
                try:
                    await asyncio.wait_for(self._words.wait(), WORDS_LATE_SECONDS)
                except TimeoutError:
                    return await self._again("Nobody has answered.")
                # The rest of the sentence is a moment behind its first word.
                await asyncio.sleep(0.2)
            said = what_they_said(offer.heard, offer.question)
            wanted = {Said.YES, Said.DROP} if offer.decision == REMOVE else {Said.YES}
            if offer.decision == APPROVE and said is Said.DROP:
                return {
                    "error": "They want it removed, not set. Call read_back with decision remove."
                }
            if said not in wanted:
                log_event(logger, "live.not_a_yes", said=said.value)
                return await self._again(
                    "Their words were not a plain yes. If they asked for a change, call "
                    "read_back with the change. If they said no, call their_answer with no."
                )
            if self._watch is not None:
                await self._watch.settle()
            if self._watch is None or not self._watch.owner_recently:
                watch = self._watch
                more = (
                    watch is not None
                    and not (watch.stranger or watch.blind or offer.asked_for_more)
                )
                log_event(logger, "live.voice_not_sure", known=watch is not None, more=more)
                if more:
                    # A bare "yes" can be too short to know anyone by. The
                    # question has been read out, so it need not be again.
                    offer.asked_for_more, offer.heard = True, ""
                    offer.read_at = self._clock()
                    self._words.clear()
                    return {
                        "error": "That was too short to tell their voice by. Nothing was done.",
                        "say_exactly": SAY_MORE,
                        "rules": "When they answer, call their_answer again.",
                    }
                await self._show("tap")
                return {
                    "error": "Their voice could not be matched, so this one needs a tap. Ask "
                    "them to tap Yes on the screen. Do not say it is done."
                }
            return await self._do(offer, offer.heard.strip()[:200])

    async def tapped(self, offer_id: str, yes: bool) -> str | None:
        """Yes or No on the card. What to tell the model, or None if it is
        about something no longer being asked."""
        async with self._busy:
            offer = self.offer
            if offer is None or offer.id != offer_id:
                return None
            if not yes:
                self.offer = None
                await self._show("gone", offer)
                return "They tapped No. It was left waiting in Approvals. Say so briefly."
            done = await self._do(offer, "tapped Yes during a talk")
            return f"They tapped Yes. {done.get('result') or done.get('error')}"

    async def _again(self, why: str) -> dict[str, Any]:
        self._asked_again += 1
        assert self.offer is not None
        self.offer.read_at = self.offer.read_in = None
        self.offer.heard = self._spoken = ""
        if self._asked_again >= 2:
            await self._show("tap")
            return {
                "error": f"{why} Nothing was done. Ask them to tap Yes or No on the screen.",
            }
        return {
            "error": f"{why} Nothing was done. Read it out again and wait for the answer.",
            "say_exactly": self.offer.question,
        }

    async def _do(self, offer: Offer, said: str) -> dict[str, Any]:
        """Used up first: whatever happens next, this yes is spent."""
        self.offer = None
        done, failed, actions = [], [], []
        for item in offer.items:
            try:
                result = await self._do_one(offer.decision, item, said)
            except AudaxityError as error:
                failed.append(f"{item.title}: {error.message}")
                continue
            if isinstance(result, Action):
                if result.status is ActionStatus.FAILED:
                    failed.append(f"{item.title}: {result.execution_result}")
                    continue
                actions.append(ActionResponse.from_domain(result).model_dump(mode="json"))
            done.append(item.title)
        await self._send(
            {
                "type": "decided",
                "offer": offer.id,
                "decision": offer.decision,
                "done": done,
                "failed": failed,
                "actions": actions if offer.decision == APPROVE else [],
            }
        )
        log_event(logger, "live.decided", decision=offer.decision, done=len(done), failed=len(failed))
        what = {
            APPROVE: "Approved. Their phone sets it as this talk ends",
            REMOVE: "Removed",
            DONE: "Marked as done",
        }[offer.decision]
        out: dict[str, Any] = {}
        if done:
            out["result"] = f"{what}: {'; '.join(done)}."
        if failed:
            out["error"] = f"This did not work: {'; '.join(failed)}. Tell them."
        return out

    async def _do_one(self, decision: str, item: Item, said: str) -> Action | Task:
        user_id = self._user.id
        if decision == DONE:
            task = await self._tasks.get(item.id, user_id=user_id)
            if _print(task) != item.print:
                raise AudaxityError("it changed while you were talking, so it was left alone")
            return await self._tasks.update(task.id, status=TaskStatus.DONE)
        action = await self._approvals.get(item.id, user_id=user_id)
        if _print(action) != item.print:
            raise AudaxityError("it changed while you were talking, so it was left alone")
        if decision == REMOVE:
            return await self._approvals.reject(item.id, reason=f"By voice: {said}", user_id=user_id)
        if item.change:
            await self._approvals.edit(
                item.id,
                title=item.change.title,
                date=item.change.date or (item.date if item.change.time else None),
                time=item.change.time,
                user_id=user_id,
            )
        return await self._approvals.approve(item.id, user_id=user_id, spoken=said)

    # --- the card ----------------------------------------------------------

    async def _show(self, state: str, offer: Offer | None = None) -> None:
        """`ask`: being read out. `tap`: only a tap will do. `gone`."""
        offer = offer or self.offer
        if offer is None:
            return
        await self._send(
            {
                "type": "offer",
                "state": state,
                "offer": offer.id,
                "decision": offer.decision,
                "items": [
                    {
                        "title": i.title,
                        "when": self._when(i.date, i.time) if i.date else None,
                    }
                    for i in offer.items
                ],
            }
        )


#: No "yes" in it, or the microphone could hear one from the speaker.
SAY_MORE = "I could not tell that was you. Answer in a full sentence, or tap the screen."


def _it(items: list[Item]) -> str:
    return "it" if len(items) == 1 else "both" if len(items) == 2 else "all three"
