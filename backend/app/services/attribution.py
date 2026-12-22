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

from enum import StrEnum

from app.core.text import normalise
from app.models.analysis import (
    MEANS_SELF,
    OWNER_GROUP,
    OWNER_SELF,
    OWNER_UNKNOWN,
    AnalysisItem,
    ConversationAnalysis,
)
from app.models.domain import ParticipationRole, Session
from app.services.voice.speakers import OTHER_LABEL, YOU_LABEL, speaker_of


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


def resolve_owner(
    item: AnalysisItem,
    analysis: ConversationAnalysis,
    session: Session,
    *,
    user_name: str | None = None,
) -> tuple[str, OwnerEvidence, list[str]]:
    """The owner, the evidence for it, and the candidates if it is open.

    Returns the owner string unchanged for anything the model already
    settled. The work is only for `OWNER_SELF`.

    A resolved self stays the string `OWNER_SELF` rather than becoming the
    user's name. It needs no name to be unambiguous, the UI renders it as
    "you", and the people index never gets a contact called self.
    """
    if item.owner == OWNER_GROUP:
        return OWNER_GROUP, OwnerEvidence.GROUP, []
    if item.owner == OWNER_UNKNOWN:
        return OWNER_UNKNOWN, OwnerEvidence.UNKNOWN, []
    if item.owner != OWNER_SELF:
        return item.owner, OwnerEvidence.NAMED, []

    others = other_speakers(analysis, session, user_name=user_name)

    # "I will ..." is the speaker's. When the line was recognised by voice,
    # the voice says who the speaker was - the one thing grammar cannot.
    voice = speaker_of(session.transcript, item.source_quote)
    if voice == YOU_LABEL:
        return OWNER_SELF, OwnerEvidence.VOICE, []
    if voice and voice != OTHER_LABEL:
        return voice, OwnerEvidence.VOICE, []
    if voice == OTHER_LABEL:
        # Not the user, and nobody we know by voice. Still a question, but
        # the user is no longer one of the answers.
        return OWNER_UNKNOWN, OwnerEvidence.UNRESOLVED_SPEAKER, others

    if others:
        # Somebody said "I will" and we cannot tell who. The candidates go
        # back with it so the app can ask rather than assert.
        #
        # This is the case acoustic speaker ID would settle, and the only
        # one. Until then a question beats both a guess and a silence.
        return (
            OWNER_UNKNOWN,
            OwnerEvidence.UNRESOLVED_SPEAKER,
            [user_name or "you", *others],
        )

    # Nobody else was in the conversation, so the speaker was the user.
    stated = any(
        part.role is not ParticipationRole.MENTIONED
        for part in session.participants
    )
    return (
        OWNER_SELF,
        OwnerEvidence.STATED_ALONE if stated else OwnerEvidence.SOLE_SPEAKER,
        [],
    )
