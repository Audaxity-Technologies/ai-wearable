"""Feedback, and the preferences it becomes.

This is how the assistant gets to know how someone likes things done, without
training anything. A thumbs down with a reason becomes one plain instruction;
the instruction travels with the next prompt. It takes effect on the very next
answer, it can be read, and it can be removed - none of which is true of a
reward signal fed to a model.

Three rules:

- **Reasons map to fixed sentences, written here.** No model decides what the
  user meant by a thumbs down.
- **A note is kept word for word.** It is the user's own instruction.
- **Style only.** The block says so, and "wrong" never becomes a preference.
  A like must not teach the assistant to say what pleases over what the
  sources support.
"""

from __future__ import annotations

from app.core.errors import NotFoundError
from app.core.logging import get_logger, log_event
from app.models.feedback import (
    Feedback,
    FeedbackReceipt,
    FeedbackRequest,
    FeedbackTarget,
    Preference,
    Rating,
    Reason,
)
from app.repositories.base import Repository

logger = get_logger(__name__)

NOTE_KEY = "note"

#: Notes that reach a prompt, newest first. More would start to compete with
#: the rules the prompts were written around.
MAX_NOTES = 6

#: reason -> (what it is about, the instruction)
_RULES: dict[Reason, tuple[str, str]] = {
    Reason.TOO_LONG: ("length", "Keep it short: say the main thing and stop."),
    Reason.TOO_SHORT: ("length", "Give more detail than the bare minimum."),
    Reason.TOO_VAGUE: ("detail", "Be specific: name the person, the day and the thing."),
    Reason.TOO_FORMAL: ("tone", "Write casually, the way a friend would."),
    Reason.TOO_CASUAL: ("tone", "Write in a more professional tone."),
}

_BLOCK = """

HOW THIS USER LIKES IT WRITTEN
------------------------------
Style only. These never override the rules you were given: what is true, what
may be cited and the output format stay exactly as stated.
{lines}
"""


class FeedbackService:
    def __init__(
        self,
        *,
        feedback: Repository[Feedback],
        preferences: Repository[Preference],
    ) -> None:
        self._feedback = feedback
        self._preferences = preferences

    async def record(self, request: FeedbackRequest, *, user_id: str) -> FeedbackReceipt:
        """Store a rating. Passing an `id` replaces that one and what it taught."""
        fields = request.model_dump(exclude={"id"})
        if request.id:
            entry = await self._feedback.get(request.id)
            if entry is None or entry.user_id != user_id:
                raise NotFoundError(f"Feedback not found: {request.id}")
            entry = entry.model_copy(update=fields)
            entry.touch()
            for old in await self._preferences.list(user_id=user_id, feedback_id=entry.id):
                await self._preferences.delete(old.id)
        else:
            entry = Feedback(user_id=user_id, **fields)
        await self._feedback.put(entry)

        learnt = await self._learn(entry) if entry.rating is Rating.DOWN else []
        log_event(
            logger,
            "feedback.recorded",
            user_id=user_id,
            target=entry.target.value,
            rating=entry.rating.value,
            reasons=[r.value for r in entry.reasons],
            learnt=len(learnt),
        )
        return FeedbackReceipt(id=entry.id, learnt=learnt)

    async def _learn(self, entry: Feedback) -> list[Preference]:
        wanted = dict(_RULES[r] for r in entry.reasons if r in _RULES)
        existing = await self._preferences.list(user_id=entry.user_id, scope=entry.target)

        learnt: list[Preference] = []
        for key, text in wanted.items():
            for old in existing:
                if old.key == key:
                    await self._preferences.delete(old.id)
            learnt.append(self._preference(entry, key, text))
        if entry.note and not any(
            p.key == NOTE_KEY and p.text.casefold() == entry.note.casefold()
            for p in existing
        ):
            learnt.append(self._preference(entry, NOTE_KEY, entry.note))
        for preference in learnt:
            await self._preferences.put(preference)
        return learnt

    @staticmethod
    def _preference(entry: Feedback, key: str, text: str) -> Preference:
        return Preference(
            user_id=entry.user_id,
            scope=entry.target,
            key=key,
            text=text,
            feedback_id=entry.id,
        )

    async def preferences(self, user_id: str) -> list[Preference]:
        rows = await self._preferences.list(user_id=user_id)
        return sorted(rows, key=lambda p: p.created_at, reverse=True)

    async def forget(self, preference_id: str, *, user_id: str) -> None:
        found = await self._preferences.get(preference_id)
        if found is None or found.user_id != user_id:
            raise NotFoundError(f"Preference not found: {preference_id}")
        await self._preferences.delete(preference_id)

    async def prompt_block(self, user_id: str | None, scope: FeedbackTarget) -> str:
        """To append to a user prompt. Empty when nothing has been learnt, so
        the prompt is then exactly what it was without this feature.

        Never raises: a preference is not worth losing an answer over.
        """
        if not user_id:
            return ""
        try:
            rows = [p for p in await self.preferences(user_id) if p.scope is scope]
        except Exception as exc:  # noqa: BLE001 - see above
            log_event(logger, "feedback.unavailable", error=repr(exc)[:200])
            return ""
        notes = [p for p in rows if p.key == NOTE_KEY][:MAX_NOTES]
        chosen = [p for p in rows if p.key != NOTE_KEY] + notes
        if not chosen:
            return ""
        return _BLOCK.format(lines="\n".join(f"- {p.text}" for p in chosen))
