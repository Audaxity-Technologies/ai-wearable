"""Who owns a commitment, and on what evidence.

## The gap this closes

The extraction prompt says, for a commitment, "owner = the speaker". The
model cannot obey that: it is handed a transcript with no speaker labels, so
when nobody is named it answers `"unknown"` - correctly, because inventing
an owner is the costliest error this product makes.

The result was that 83% of real tasks had owner `unknown`, on a product
whose entire thesis is who committed to what. That is not a model failure.
It is a missing vocabulary: the model knew perfectly well that *the speaker*
took it on, and had no way to say so.

So `OWNER_SELF` exists. The model says "whoever was speaking", which it
genuinely knows from the grammar, and resolving that to a person happens
here, where the evidence lives.

## Why this is not the same as guessing

Every resolution carries the evidence that produced it, and the weak ones
are not resolved at all - they become a question the user can answer in one
tap, which is better than a silent guess AND better than a silent
`unknown`.

    STATED_ALONE   the user said who was there, and it was nobody else
    SOLE_SPEAKER   no second speaker was detected in the conversation
    NAMED          the model named a person outright
    GROUP          "we"
    UNRESOLVED     somebody said "I will", and more than one person could
                   have been speaking. ASK.
    UNKNOWN        nothing to go on

`STATED_ALONE` rests on user-stated participation, which the session model
calls the one piece of attribution evidence that is certain. `SOLE_SPEAKER`
rests on the model's own participant list and is weaker - it is a reading of
the transcript, not a fact about the room - so it is recorded as a different
kind of evidence rather than being quietly blended in.

## What acoustic speaker ID would add

It turns most `UNRESOLVED` into a real answer. Lines recognised by voice
carry a tag in the transcript (`services/voice/speakers.py`); a first-person
item on a tagged line belongs to whoever the tag names (`VOICE`). A line
whose voice could not be told keeps the rules above.
"""

from __future__ import annotations

from collections.abc import Iterable
from enum import StrEnum

from app.core.text import normalise
from app.models.analysis import (
    MEANS_SELF,
    OWNER_GROUP,
    OWNER_SELF,
    OWNER_UNKNOWN,
    AnalysisItem,
    ConversationAnalysis,
    SpeechAct,
)
from app.models.domain import ParticipationRole, Session
from app.services.voice.speakers import (
    OTHER_LABEL,
    YOU_LABEL,
    is_unnamed,
    speaker_of,
    voices_in,
)


class OwnerEvidence(StrEnum):
    """Why we believe this owner. Shown to the user, never just stored."""

    #: The model named somebody outright.
    NAMED = "named"
    #: "we", "us", "let's".
    GROUP = "group"
    #: The speaker took it on, and the user told us nobody else was there.
    STATED_ALONE = "stated_alone"
    #: The speaker took it on, and no second speaker appears in the
    #: conversation. A reading of the transcript, not a fact about the room.
    SOLE_SPEAKER = "sole_speaker"
    #: The speaker took it on and more than one person could have been
    #: speaking. Worth asking about; never worth guessing.
    UNRESOLVED_SPEAKER = "unresolved_speaker"
    #: Nothing to go on.
    UNKNOWN = "unknown"
    #: The line was recognised by voice: the user's, or a known person's.
    VOICE = "voice"
    #: The request was made to this person: "can you send it", said by the
    #: other voice in a two-person conversation.
    ADDRESSED = "addressed"
    #: Said by a voice that is not the user's and that nobody has named.
    #: Certain about whose it is NOT, which is what keeps it off the user's
    #: list; not an identity, so it links to no person.
    OTHER_VOICE = "other_voice"

    #: A person said who it was. The strongest evidence there is, and the
    #: only one no inference may overturn.
    #:
    #: Adopted from Omi, whose rule is that manual assignment *is* authority
    #: and whose storage doc states the companion plainly: "Speaker names
    #: require identity evidence or a manual correction: a contact name or
    #: meeting roster alone does not identify a voice."
    #:
    #: Ours was missing the first half. `TaskService.update` set the owner
    #: string and left the evidence reading `unresolved_speaker`, so a task
    #: a person had already settled still carried its candidate list and
    #: still answered `should_ask` - the app would keep putting a question
    #: that had been answered. Two blocks away the same method marks a date
    #: the user sets as CONFIDENT "by definition", which is exactly the right
    #: instinct applied to the other field.
    USER_ASSIGNED = "user_assigned"

    @property
    def is_attributed(self) -> bool:
        return self not in {
            OwnerEvidence.UNRESOLVED_SPEAKER,
            OwnerEvidence.UNKNOWN,
            OwnerEvidence.OTHER_VOICE,
        }

    @property
    def is_authoritative(self) -> bool:
        """Whether a person established this, and inference must leave it be.

        Only `USER_ASSIGNED`. `STATED_ALONE` comes closest among the others -
        the user told us who was in the room - but that is the user answering
        "who was there", not "who said this sentence", and the difference is
        the whole reason the uncertain band exists.
        """
        return self is OwnerEvidence.USER_ASSIGNED

    @property
    def should_ask(self) -> bool:
        """Whether the app has a question worth putting to the user.

        Only when there is a real choice to offer. "Unknown" with no
        candidates is not a question, it is an absence.
        """
        return self is OwnerEvidence.UNRESOLVED_SPEAKER


def other_speakers(
    analysis: ConversationAnalysis, session: Session, *, user_name: str | None
) -> list[str]:
    """Everyone except the account holder who appears to have spoken.

    Two sources, deliberately unioned rather than one preferred: the user's
    own labelling is certain but usually absent, and the model's participant
    list is always present but is a reading. Someone named by either is
    enough to make "who said this" a real question.

    Mentioned-but-absent people are excluded. Talking ABOUT Priya does not
    put her in the room, and treating it as if it did would make almost
    every conversation ambiguous.
    """
    mine = normalise(user_name or "")
    found: list[str] = []

    for participant in session.participants:
        if participant.role is ParticipationRole.SELF:
            continue
        if participant.role is ParticipationRole.MENTIONED:
            continue
        if participant.name not in found:
            found.append(participant.name)

    for participant in analysis.participants:
        if not participant.speaking:
            continue
        # The model sometimes lists the speaker as "self". That is the
        # account holder, not a second voice in the room.
        if normalise(participant.name) in MEANS_SELF | {mine}:
            continue
        if participant.name not in found:
            found.append(participant.name)

    return found


def only_one_spoke(
    analysis: ConversationAnalysis | None, session: Session, *, names: Iterable[str]
) -> bool:
    """Nobody but one speaker. Probably the account holder; it may also be a
    lecture. Says nothing of voices: a line heard as somebody else's settles
    it the other way, and the caller has the lines."""
    if analysis is None:
        return False
    mine = {normalise(name) for name in names}
    return not any(
        normalise(name) not in mine
        for name in other_speakers(analysis, session, user_name=None)
    )


def _names_heard(voices: Iterable[str], others: list[str]) -> list[str]:
    """The people a question can offer: names first, then "Someone else"."""
    found = list(others)
    for label in sorted(voices):
        if not is_unnamed(label) and label not in found:
            found.append(label)
    if any(is_unnamed(label) for label in voices) and not found:
        found.append(OTHER_LABEL)
    return found


def _only_other(session: Session, heard: set[str]) -> str | None:
    """The one other person, when the user told us who it was.

    One unnamed voice and one person the user says was there is the same
    person. The model's own participant list is not enough for this: it
    reads names out of the words, and a name in the words is not a voice.
    """
    stated = [
        part.name
        for part in session.participants
        if part.role is ParticipationRole.SPOKE and part.source == "user"
    ]
    return stated[0] if len(stated) == 1 and len(heard) == 1 else None


def said_by(item: AnalysisItem, session: Session) -> str | None:
    """The voice tag of the line an item was quoted from."""
    return speaker_of(session.transcript, item.source_quote)


def resolve_owner(
    item: AnalysisItem,
    analysis: ConversationAnalysis,
    session: Session,
    *,
    user_name: str | None = None,
) -> tuple[str, OwnerEvidence, list[str]]:
    """The owner, the evidence for it, and the candidates if it is open.

    A resolved self stays the string `OWNER_SELF` rather than becoming the
    user's name. It needs no name to be unambiguous, the UI renders it as
    "you", and the people index never gets a contact called self.

    Reads `raw_owner` when it is set, so an item already attributed can be
    attributed again after a correction and give the right new answer.

    What the voice settles, and in which direction:

    - "I will ..." is the speaker's. Known voice: theirs. A voice that is
      not the user's: "Someone else", never the user.
    - "Can you ..." is the listener's. Said by the other person to the user,
      it is the user's; said by the user, it is the other person's.
    - Heard but never spoken by the user (a lecture, a talk nearby): someone
      else's promise is theirs, and anything else is a question. It may well
      concern the user, so it is asked and not thrown away.
    """
    raw = item.raw_owner or item.owner
    if normalise(raw) == "you":
        raw = OWNER_UNKNOWN
    you = user_name or "you"

    voice = said_by(item, session)
    voices = voices_in(session.transcript)
    heard = voices - {YOU_LABEL}
    user_spoke = YOU_LABEL in voices
    others = other_speakers(analysis, session, user_name=user_name)
    not_the_user = voice is not None and voice != YOU_LABEL
    overheard = session.owner_voice_known and not user_spoke and bool(heard)

    asked = item.act is SpeechAct.ASSIGNMENT
    if asked and raw in {OWNER_SELF, OWNER_UNKNOWN} and not_the_user:
        if user_spoke and len(heard) == 1 and len(others) <= 1:
            return OWNER_SELF, OwnerEvidence.ADDRESSED, []
        return (
            OWNER_UNKNOWN,
            OwnerEvidence.UNRESOLVED_SPEAKER,
            [you, *_names_heard(heard, others)],
        )
    if asked and raw == OWNER_UNKNOWN and voice == YOU_LABEL and len(heard) == 1:
        label = next(iter(heard))
        if not is_unnamed(label):
            return label, OwnerEvidence.ADDRESSED, []
        if name := _only_other(session, heard):
            return name, OwnerEvidence.ADDRESSED, []
        return OTHER_LABEL, OwnerEvidence.OTHER_VOICE, others

    if raw in {OWNER_GROUP, OWNER_UNKNOWN} and not (
        item.act is SpeechAct.COMMITMENT and raw == OWNER_UNKNOWN and voice
    ):
        if overheard and not_the_user:
            return (
                OWNER_UNKNOWN,
                OwnerEvidence.UNRESOLVED_SPEAKER,
                [you, *_names_heard(heard, others)],
            )
        if raw == OWNER_GROUP:
            return OWNER_GROUP, OwnerEvidence.GROUP, []
        return OWNER_UNKNOWN, OwnerEvidence.UNKNOWN, []
    if raw not in {OWNER_SELF, OWNER_UNKNOWN}:
        return raw, OwnerEvidence.NAMED, []

    # "I will ..." is the speaker's. When the line was recognised by voice,
    # the voice says who the speaker was - the one thing grammar cannot.
    if voice == YOU_LABEL:
        return OWNER_SELF, OwnerEvidence.VOICE, []
    if voice and not is_unnamed(voice):
        return voice, OwnerEvidence.VOICE, []
    if voice:
        if name := _only_other(session, heard):
            return name, OwnerEvidence.VOICE, []
        # Not the user, and nobody we know. Their promise, kept as theirs.
        return OTHER_LABEL, OwnerEvidence.OTHER_VOICE, others

    if others or heard:
        # Somebody said "I will" on a line whose voice could not be told, and
        # more than one person was speaking. A question beats both a guess
        # and a silence.
        return (
            OWNER_UNKNOWN,
            OwnerEvidence.UNRESOLVED_SPEAKER,
            [you, *_names_heard(heard, others)],
        )

    # No other voice. That makes the speaker the user only if nothing says
    # otherwise: an enrolled voice that matched no line at all does.
    stated = any(
        part.role is not ParticipationRole.MENTIONED
        for part in session.participants
    )
    if session.owner_voice_known and not user_spoke and not stated:
        return OWNER_UNKNOWN, OwnerEvidence.UNRESOLVED_SPEAKER, [you, OTHER_LABEL]
    return (
        OWNER_SELF,
        OwnerEvidence.STATED_ALONE if stated else OwnerEvidence.SOLE_SPEAKER,
        [],
    )


def attribute(analysis: ConversationAnalysis, session: Session) -> None:
    """Write whose each item is onto the analysis, in place.

    Done once, right after extraction, so the day view, the conversation
    page, Ask and memory all read one decision. Before this only tasks were
    attributed; everything else read the model's "self", which means
    "whoever was speaking", as the user.
    """
    for item in analysis.items:
        if item.raw_owner is None:
            item.raw_owner = item.owner
        owner, evidence, candidates = resolve_owner(item, analysis, session)
        item.owner = owner
        item.owner_evidence = evidence.value
        item.owner_candidates = candidates
        item.said_by = said_by(item, session)
