"""Daily briefing and wake requests.

Two user-facing features share this module because both are "the backend
decides it is time to interrupt you":

- **Wake request** - something outside the app asks you to start recording.
  It sends an interrupting notification; it does NOT start the microphone.
  Starting recording silently from a remote trigger would be covert
  recording, which the product explicitly forbids and which Android blocks
  from the background anyway. The notification is the wake-up call; the tap
  is the consent.

- **Daily briefing** - a morning summary of what is due, what is overdue and
  what still needs a date confirmed, so the day starts with the things that
  would otherwise be forgotten.
"""

from __future__ import annotations

import datetime as dt
from collections.abc import Sequence
from zoneinfo import ZoneInfo

from pydantic import BaseModel, Field

from app.core.logging import get_logger, log_event
from app.core.time_utils import utc_now
from app.models.actions import Action
from app.models.analysis import ConversationAnalysis, SpeechAct
from app.models.domain import Session
from app.models.tasks import TaskStatus
from app.models.users import User
from app.services import overlaps
from app.services.auth import AuthService
from app.services.loops import LoopSide
from app.services.notices import Notice
from app.services.notifications import (
    NotificationKind,
    PushMessage,
    PushResult,
)
from app.services.overlaps import Span
from app.services.tasks import TaskService

logger = get_logger(__name__)

#: How many quiet things the morning notification may mention. Far below
#: the in-app cap: a notification is read in about a second, and the fourth
#: line is what makes someone swipe the whole thing away.
BRIEFING_FOLLOW_UPS = 3


class Briefing(BaseModel):
    """What the user needs to know this morning."""

    user_id: str
    local_date: dt.date
    greeting: str
    due_today: list[str] = Field(default_factory=list)
    overdue: list[str] = Field(default_factory=list)
    needs_clarification: list[str] = Field(default_factory=list)
    pending_approvals: int = 0

    #: Things that have gone quiet - a promise nothing has mentioned in
    #: weeks, an ask nobody answered. These were already computed and shown
    #: inside the app, where they are only seen by someone who opens the app
    #: and scrolls. The one thing that reliably reaches a person is the
    #: morning notification, so the most useful of them now ride along.
    #:
    #: Capped hard. See `models/noticing`: the cap is the design. A briefing
    #: that lists everything that has gone quiet is a briefing people stop
    #: reading, and it takes the overdue dates down with it.
    follow_ups: list[str] = Field(default_factory=list)

    @property
    def is_empty(self) -> bool:
        return not (
            self.due_today
            or self.overdue
            or self.needs_clarification
            or self.pending_approvals
            or self.follow_ups
        )

    def headline(self) -> str:
        if self.is_empty:
            return "Nothing on your plate"
        bits: list[str] = []
        if self.due_today:
            bits.append(f"{len(self.due_today)} due today")
        if self.overdue:
            bits.append(f"{len(self.overdue)} overdue")
        if self.pending_approvals:
            bits.append(f"{self.pending_approvals} to approve")
        if self.needs_clarification:
            bits.append(f"{len(self.needs_clarification)} need a date")
        if self.follow_ups:
            bits.append(f"{len(self.follow_ups)} gone quiet")
        return " · ".join(bits)

    def body(self) -> str:
        if self.is_empty:
            return "No commitments recorded for today."
        lines: list[str] = []
        for title in self.overdue[:3]:
            lines.append(f"Overdue: {title}")
        for title in self.due_today[:3]:
            lines.append(f"Today: {title}")
        for title in self.needs_clarification[:2]:
            lines.append(f"Needs a date: {title}")
        # Last, and at most two: dates are actionable this morning, a
        # three-week silence is not.
        for title in self.follow_ups[:2]:
            lines.append(f"Gone quiet: {title}")
        remaining = (
            len(self.overdue)
            + len(self.due_today)
            + len(self.needs_clarification)
            + len(self.follow_ups)
        ) - len(lines)
        if remaining > 0:
            lines.append(f"and {remaining} more")
        return "\n".join(lines)


#: What a notification says while the lock is on.
HIDDEN_NOTICE = {"title": "Audaxity", "body": "Something is ready for you."}


def _spelt(day: str, time: str) -> str:
    """ "Fri 1 Jan, 11:15 am": read at a glance, unlike what is stored."""
    try:
        at = dt.datetime.fromisoformat(f"{day}T{time}")
    except ValueError:
        return f"{day} at {time}"
    return f"{at:%a} {at.day} {at:%b}, {at.hour % 12 or 12}:{at:%M} {'am' if at.hour < 12 else 'pm'}"


class BriefingService:
    def __init__(
        self,
        *,
        auth: AuthService,
        tasks: TaskService,
        actions,  # ApprovalService; imported lazily to avoid a cycle
        push,  # ExpoPushDriver | NullPushDriver
        notices=None,  # NoticeService; what could not be pushed
        lock=None,  # LockService; with the lock on, notifications say nothing
        insights=None,  # InsightService; optional so the briefing still
        # builds for callers that do not wire it.
    ) -> None:
        self._auth = auth
        self._tasks = tasks
        self._actions = actions
        self._push = push
        self._notices = notices
        self._lock = lock
        self._insights = insights

    # --- briefing ---------------------------------------------------------

    async def build(self, user: User) -> Briefing:
        local_now = utc_now().astimezone(self._zone(user.tz))
        today = local_now.date()

        open_tasks = await self._tasks.list_tasks(
            user_id=user.id, status=TaskStatus.PENDING
        )
        pending = await self._actions.list_pending(user_id=user.id)

        follow_ups: list[str] = []
        if self._insights is not None:
            noticed = await self._insights.noticings(
                user_id=user.id, tz=user.tz, limit=BRIEFING_FOLLOW_UPS
            )
            # Anything with a real date is already reported above as due or
            # overdue; repeating it as "gone quiet" would double-count the
            # same task in one notification.
            due_titles = {t.title for t in open_tasks if t.due_date}
            follow_ups = [
                item.title
                for item in noticed.noticings
                if item.title not in due_titles
            ]

        return Briefing(
            user_id=user.id,
            local_date=today,
            greeting=self._greeting(local_now, user.display_name),
            due_today=[t.title for t in open_tasks if t.due_date == today],
            overdue=[t.title for t in open_tasks if self._tasks.is_overdue(t)],
            needs_clarification=[
                t.title for t in open_tasks if t.needs_clarification
            ],
            pending_approvals=len(pending),
            follow_ups=follow_ups,
        )

    async def send_briefing(self, user: User) -> PushResult:
        briefing = await self.build(user)
        result = await self._deliver(
            user.id,
            PushMessage(
                to=[],
                title=f"{briefing.greeting} — {briefing.headline()}",
                body=briefing.body(),
                data={
                    "kind": NotificationKind.DAILY_BRIEFING.value,
                    "route": "/tasks",
                },
            ),
        )
        log_event(
            logger,
            "briefing.sent",
            user_id=user.id,
            due_today=len(briefing.due_today),
            overdue=len(briefing.overdue),
            sent=result.sent,
            failed=result.failed,
        )
        return result

    async def due_for_briefing(self, user: User, *, now: dt.datetime | None = None) -> bool:
        """True when the user's local clock has just passed their briefing time.

        A five-minute window, so a scheduler that ticks every minute fires
        once rather than not at all if a tick is missed.
        """
        if not user.briefing_enabled:
            return False
        local = (now or utc_now()).astimezone(self._zone(user.tz))
        hour, minute = (int(part) for part in user.briefing_time.split(":"))
        target = local.replace(hour=hour, minute=minute, second=0, microsecond=0)
        delta = (local - target).total_seconds()
        return 0 <= delta < 300

    # --- wake request -----------------------------------------------------

    async def send_wake_request(
        self, user: User, *, reason: str = "", source: str = "api"
    ) -> PushResult:
        """Ask the user to start recording. Never starts it.

        The notification interrupts; tapping it opens the app ready to
        record, and the user still presses the button. That tap is the
        consent, and it is what keeps this from being covert recording.
        """
        detail = reason.strip() or "Tap to start recording."
        result = await self._deliver(
            user.id,
            PushMessage(
                to=[],
                title="Start recording?",
                body=detail,
                data={
                    "kind": NotificationKind.WAKE_REQUEST.value,
                    "route": "/",
                    "arm_recording": "true",
                    "reason": detail,
                },
                sound="default",
                priority="high",
                channel_id="wake",
            ),
        )
        log_event(
            logger,
            "wake.requested",
            user_id=user.id,
            source=source,
            sent=result.sent,
        )
        return result

    async def notify_actions_ready(
        self,
        user_id: str,
        count: int,
        actions: Sequence[Action] | None = None,
    ) -> PushResult:
        """Tell the user a conversation finished and needs review.

        When something was scheduled at a known hour, the notification says
        what and when instead of a count. A user who has just agreed to be
        somewhere at five should not have to open the app to find out that
        is what the app noticed - "2 actions waiting" is a number, and the
        thing they actually care about is the five o'clock.
        """
        if count <= 0:
            return PushResult()
        title, body = self._describe(count, actions or [])
        times = [span for action in actions or [] if (span := overlaps.of_action(action))]
        if times and (taken := await self._taken(user_id, actions or [])):
            body = f"{body} {taken}"
        return await self._deliver(
            user_id,
            PushMessage(
                to=[],
                title=title,
                body=body,
                data={
                    "kind": NotificationKind.ACTIONS_READY.value,
                    "route": "/approvals",
                },
            ),
            session_id=(actions[0].source_session_id or None) if actions else None,
            times=times,
        )

    async def _taken(self, user_id: str, actions: Sequence[Action]) -> str | None:
        """Said once, and calmly: nothing has been set yet."""
        tasks = await self._tasks.list_tasks(user_id=user_id, status=TaskStatus.PENDING)
        sides = await self._tasks.sides(user_id, tasks)
        mine = [t for t in tasks if sides[t.id] is not LoopSide.THEIRS]
        found = overlaps.clash(actions, mine)
        if found is None:
            return None
        return f"“{found[0].title}” overlaps “{found[1].title}”."

    async def notify_notes_ready(
        self, session: Session, analysis: ConversationAnalysis
    ) -> PushResult:
        """A talk that produced something to read, but nothing to approve.

        `notify_actions_ready` covers the rest; without this, a meeting that
        was all decisions and notes finished in silence. Small talk still
        does: a notification for every chat is how people turn them off.
        Counts only, never the words: this shows on a locked screen.
        """
        if analysis.degraded:
            return PushResult()
        if await self._actions.list_actions(
            user_id=session.user_id, session_id=session.id
        ):
            return PushResult()  # already told, with more to say
        decisions = sum(item.act is SpeechAct.DECISION for item in analysis.items)
        found = [
            f"{count} {one if count == 1 else many}"
            for count, one, many in (
                (decisions, "decision", "decisions"),
                (len(analysis.notes), "topic of notes", "topics of notes"),
            )
            if count
        ]
        if not found:
            return PushResult()
        return await self._deliver(
            session.user_id,
            PushMessage(
                to=[],
                title="Your notes are ready",
                body=f"{' and '.join(found)}. Tap to read, ask or share.",
                data={
                    "kind": NotificationKind.NOTES_READY.value,
                    "route": f"/conversation/{session.id}",
                },
            ),
            session_id=session.id,
        )

    async def _deliver(
        self, user_id: str, message: PushMessage, *, session_id: str | None = None,
        times: Sequence[Span] = (),
    ) -> PushResult:
        """Push it, or leave it for the phone to collect. Never both.

        With the lock on, the words stay inside the app: a notification is
        read by whoever is looking at the phone.
        """
        if (
            self._lock is not None
            and message.data["kind"] != NotificationKind.WAKE_REQUEST.value
            and await self._lock.enabled(user_id)
        ):
            message = message.model_copy(update=dict(HIDDEN_NOTICE))
            times = ()
        result = PushResult()
        if tokens := await self._auth.push_tokens_for(user_id):
            result = await self._push.send(message.model_copy(update={"to": tokens}))
            await self._prune(result)
        if result.sent == 0 and self._notices is not None:
            await self._notices.add(
                Notice(
                    user_id=user_id,
                    kind=message.data["kind"],
                    title=message.title,
                    body=message.body,
                    route=message.data["route"],
                    session_id=session_id,
                    times=list(times),
                )
            )
        return result

    @staticmethod
    def _describe(count: int, actions: Sequence[Action]) -> tuple[str, str]:
        """Title and body: the soonest timed item, or a plain count."""
        others = f"{count - 1} more waiting." if count > 1 else ""

        timed = [
            action
            for action in actions
            if action.payload.get("time") and action.payload.get("date")
        ]
        if timed:
            # Soonest first, so the notification leads with what is closest.
            timed.sort(
                key=lambda a: (a.payload.get("date"), a.payload.get("time"))
            )
            soonest = timed[0]
            when = _spelt(soonest.payload["date"], soonest.payload["time"])
            unsure = (
                " Morning or evening was not clear."
                if soonest.needs_clarification
                else ""
            )
            return (
                soonest.title,
                f"{when}. Tap to set an alarm.{unsure} {others}".strip(),
            )

        drafts = [a for a in actions if a.payload.get("message")]
        if drafts:
            return (
                f"A message to {drafts[0].payload['to']} is ready",
                f"{drafts[0].reason} Read it, then send it yourself. {others}".strip(),
            )

        return (
            "Conversation processed",
            f"{count} action{'' if count == 1 else 's'} waiting for "
            "your approval.",
        )

    # --- helpers ----------------------------------------------------------

    async def _prune(self, result: PushResult) -> None:
        """Clear push tokens Expo reports as dead."""
        for token in result.invalid_tokens:
            for device in await self._auth._devices.list(push_token=token):  # noqa: SLF001
                device.push_token = None
                device.touch()
                await self._auth._devices.put(device)  # noqa: SLF001
            log_event(logger, "push.token_pruned")

    @staticmethod
    def _zone(tz: str) -> ZoneInfo:
        try:
            return ZoneInfo(tz)
        except Exception:  # pragma: no cover - defensive
            return ZoneInfo("UTC")

    @staticmethod
    def _greeting(local: dt.datetime, name: str) -> str:
        hour = local.hour
        part = (
            "Good morning"
            if hour < 12
            else "Good afternoon"
            if hour < 18
            else "Good evening"
        )
        return f"{part}, {name}" if name else part
