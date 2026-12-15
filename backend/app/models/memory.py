"""Persistent memory schema.

Memory is entity-centric, not transcript-centric: one row per person, project
or durable fact, accumulating evidence across conversations. That is what lets
the assistant answer "what is still pending on the wearable prototype?" using
Monday's and Wednesday's conversations together.

Three properties the brief insists on, encoded here:

- **Provenance.** Every memory keeps `source_session_ids` and the quotes that
  produced it, so the app can always answer "why do you believe this?".
- **Selectivity.** Not every sentence becomes a memory. See
  `services/memory.py` for the rules.
- **Conflicts are preserved, never overwritten.** When a new conversation
  contradicts an older memory, both rows survive and point at each other via
  `conflicts_with`. Silently replacing the old one would destroy exactly the
  information a user needs ("we moved that deadline, didn't we?").
"""

from __future__ import annotations

import datetime as dt
from enum import StrEnum

from pydantic import BaseModel, Field

from app.core.time_utils import utc_now
from app.models.domain import StoredModel


class MemoryLayer(StrEnum):
    """Whether a fact has been adjudicated, and how it settled.

    Adopted from Omi (`docs/memory/domain_model.md`). One store with a field,
    never three collections - a fact that moves between layers must not move
    between tables, or "where is it" becomes a question asked before "is it
    true" can be.

        SHORT_TERM  heard and recorded. Searchable, answerable, citable - and
                    not yet part of what we would call knowing something.
                    Every intake starts here, with no exceptions.
        LONG_TERM   adjudicated and corroborated. The only writer is
                    `MemoryService.adjudicate`.
        ARCHIVE     settled as no longer live: superseded, corrected away, or
                    resolved against. Still readable, still in the history,
                    never current.

    The distinction `confidence` could not make: a fact asserted once in
    passing and a fact confirmed across four conversations were the same kind
    of row with different numbers on it.
    """

    SHORT_TERM = "short_term"
    LONG_TERM = "long_term"
    ARCHIVE = "archive"


#: How long a short-term fact has before something must decide about it.
#:
#: Their phrase, and the whole design in six words: **an adjudication
#: deadline, not a delete timer**. Reaching it never hides a fact, never
#: deletes one, and never promotes one by default. It means only that the
#: fact is now overdue a judgement, which `adjudicate` makes and
#: `needs_adjudication` reports. An item nobody adjudicates stays short-term
#: and stays visible - which is the failure mode we want, because the user can
#: see it and we can count it.
ADJUDICATION_DAYS = 7


class MemoryBasis(StrEnum):
    """How settled a memory is — the thing `confidence` cannot express.

    Adopted from Omi (`utils/memory/ARCHITECTURE.md`). Confidence says how
    sure we are that the words were said. Basis says what *kind* of statement
    they were, which is a different axis and the one that decides what a
    memory is allowed to do.

        DECIDED   somebody settled it on tape: a commitment the speaker took
                  on, or a decision that was made.
        OBSERVED  it was stated, but nobody present settled it: a requirement
                  ("we need the forms by Friday"), or work directed at a
                  person who has not agreed to it.
        PROPOSED  floated. Never admitted to memory at all.

    We already refused to store suggestions. What is new is the line between
    DECIDED and OBSERVED among the things we do store, and one rule that
    follows from it: an observed statement may not close a decided one. "We
    need the deck by Friday" restates a need; it does not overturn "we
    decided the deck ships Tuesday", and treating it as a contradiction let
    a passing remark invalidate a decision.
    """

    DECIDED = "decided"
    OBSERVED = "observed"
    PROPOSED = "proposed"


class MemoryKind(StrEnum):
    PERSON = "person"
    PROJECT = "project"
    FACT = "fact"
    PREFERENCE = "preference"  # not yet produced; reserved


class Rejection(StoredModel):
    """A fact the owner threw away, kept so extraction can stop repeating it.

    Deleting a memory used to be suppression and nothing else: the row went,
    the reason went with it, and the next conversation about the same thing
    produced the same wrong fact. The signal is the cheapest supervision this
    system will ever get - a human looked at one statement and said no - and
    we were discarding it.

    So a rejection is a record, not an absence. It carries the wording that
    was wrong, not the conversation it came from: the next extraction is a
    different transcript, and what transfers is the *shape* of the mistake
    ("recorded a suggestion as a commitment", "attributed to the wrong
    person"), which is visible in the sentence itself.

    Two limits are deliberate and live in `services/rejections.py`: only the
    newest few are ever shown to a model, and only for a while. A rejection
    list that grows without bound becomes a second prompt nobody wrote, and a
    mistake the system stopped making should stop being mentioned.
    """

    user_id: str

    #: What the memory said, verbatim, at the moment it was rejected.
    content: str

    #: Its name and kind, for the few cases where the content alone does not
    #: show what went wrong ("Manav" as a person when Manav is a project).
    name: str = ""
    kind: MemoryKind | None = None

    #: Where it came from, for auditing only. Never shown to a model: a
    #: session id means nothing to it, and the rejection must generalise.
    source_session_ids: list[str] = Field(default_factory=list)

    #: The id of the row that was removed. Dangling by design - the row is
    #: gone - and useful only for matching a rejection to a log line.
    memory_id: str = ""


class Memory(StoredModel):
    user_id: str
    kind: MemoryKind

    #: Normalised dedupe key, e.g. "person:manan" or
    #: "fact:investor pitch:finish the investor pitch". Stable across
    #: conversations: it is how re-mentions find their existing row.
    key: str
    name: str
    content: str

    #: How settled this is, and therefore what it may do to other memories.
    basis: MemoryBasis = MemoryBasis.OBSERVED

    #: Whether this has been adjudicated. Everything starts `short_term`.
    layer: MemoryLayer = MemoryLayer.SHORT_TERM

    #: When a judgement is due. Passing it changes nothing on its own - see
    #: `ADJUDICATION_DAYS`.
    adjudicate_by: dt.datetime | None = None

    #: Why this was retired, when it was: `superseded`, `corrected`, or
    #: `resolved_against`. Empty while the memory is live.
    retired_reason: str = ""

    #: Set by promotion, with the rule that justified it. A promotion nobody
    #: can account for is one nobody can audit, and "why is this in long-term
    #: memory" is the first question an audit asks.
    promoted_at: dt.datetime | None = None
    promotion_basis: str = ""

    #: What the memory is about: the project, the person, or the work itself.
    #: Recorded rather than derived at read time so an entity view can be
    #: built from it, and so "about what?" has an answer that does not
    #: require re-parsing `content`.
    subject: str = ""

    #: How the owner in `attributes` was established — an `OwnerEvidence`
    #: value. An owner asserted with no evidence and an owner the user stated
    #: look identical without it, and only one of them is safe to repeat back.
    owner_evidence: str = ""

    #: Free-form structured detail: owner, act, due_date, project, ...
    attributes: dict[str, str] = Field(default_factory=dict)

    # --- provenance ---
    source_session_ids: list[str] = Field(default_factory=list)
    source_quotes: list[str] = Field(default_factory=list)

    # --- accumulated evidence ---
    confidence: float = 0.5
    mention_count: int = 1
    first_seen: dt.datetime | None = None
    last_seen: dt.datetime | None = None

    #: Ids of memories this one contradicts. Mutual: both rows reference each
    #: other, and both stay active.
    conflicts_with: list[str] = Field(default_factory=list)

    # --- bi-temporal validity (phase E) ---------------------------------
    #
    # Two independent time axes, because they come apart constantly and the
    # gap between them is where human memory questions live.
    #
    #     observed_at  when WE HEARD it
    #     valid_from   when it became TRUE IN THE WORLD
    #     valid_to     when it stopped being true (None = still believed)
    #
    # On 3 March Pulkit says "we moved the launch to June". The new fact's
    # `observed_at` is 3 March; the old "launch is in April" gets
    # `valid_to` = 3 March - invalidated, not deleted. `conflicts_with`
    # could say the two disagreed; it could never say which was true in
    # February.

    #: When this was heard. `None` on rows written before phase E, so read
    #: it through `heard_at`.
    observed_at: dt.datetime | None = None

    #: When the fact became true. **Defaults to `observed_at`, and that is an
    #: admission rather than a measurement**: we almost never learn when
    #: something became true, only when we were told. Pretending otherwise
    #: would be false precision on the axis the whole feature rests on.
    #: A date in `attributes` (a deadline, say) is the fact's *content* and
    #: says nothing about when the fact itself held.
    valid_from: dt.datetime | None = None

    #: When a later statement replaced this. `None` means still believed.
    valid_to: dt.datetime | None = None

    #: The memory that invalidated this one. Directional, unlike
    #: `conflicts_with`, which is mutual - and direction is what makes a
    #: chain of changes walkable in order.
    superseded_by: str | None = None

    # --- human corrections ------------------------------------------------
    #
    # Kept apart from the pipeline's own conclusions on purpose. "We inferred
    # this was superseded" and "the owner told us it was wrong" are different
    # claims, and only one of them should ever be re-litigated by a later
    # recording. Without the distinction, the next conversation that mentions
    # the subject can quietly undo a correction the person made by hand.

    #: When a person last corrected this row.
    corrected_at: dt.datetime | None = None

    #: What they did: "kept", "rejected" or "edited". `None` if untouched.
    correction: str | None = None

    @property
    def was_corrected(self) -> bool:
        return self.correction is not None

    @property
    def has_conflict(self) -> bool:
        return bool(self.conflicts_with)

    @property
    def heard_at(self) -> dt.datetime:
        """When we were told, falling back to the row's creation."""
        return self.observed_at or self.created_at

    @property
    def became_true_at(self) -> dt.datetime:
        return self.valid_from or self.heard_at

    @property
    def needs_adjudication(self) -> bool:
        """Short-term, live, and past its deadline.

        Reported rather than acted on. The row keeps answering questions
        exactly as before; this only says a judgement is owed.
        """
        if self.layer is not MemoryLayer.SHORT_TERM:
            return False
        if self.valid_to is not None:
            return False
        return self.adjudicate_by is not None and self.adjudicate_by <= utc_now()

    @property
    def is_current(self) -> bool:
        """Still believed, i.e. nothing has replaced it."""
        return self.valid_to is None

    def was_valid_at(self, when: dt.datetime) -> bool:
        """Whether this was the believed version at `when`.

        Half-open: a fact is valid from the moment it was learned up to, but
        not including, the moment it was replaced. Otherwise the instant of a
        change would report both versions as true.
        """
        if when < self.became_true_at:
            return False
        return self.valid_to is None or when < self.valid_to

    @property
    def is_cross_conversation(self) -> bool:
        """True once more than one conversation has supported this memory."""
        return len(self.source_session_ids) > 1


class MemoryCandidate(BaseModel):
    """A proposed memory, before resolution against what is already stored."""

    kind: MemoryKind
    key: str
    name: str
    content: str
    basis: MemoryBasis = MemoryBasis.OBSERVED
    subject: str = ""
    owner_evidence: str = ""
    attributes: dict[str, str] = Field(default_factory=dict)
    source_quote: str | None = None
    confidence: float = 0.5
    #: Short description of an earlier fact this one changes, from the
    #: extractor. Lets conflict detection work when the new statement is
    #: worded differently from the original ("investor pitch deadline moved"
    #: vs "investor pitch ready by Friday").
    supersedes: str | None = None


class MemoryWriteResult(BaseModel):
    """What a single analysis did to memory. Returned for logging and tests."""

    created: list[str] = Field(default_factory=list)
    updated: list[str] = Field(default_factory=list)
    conflicted: list[str] = Field(default_factory=list)
    skipped: int = 0

    # --- why candidates were refused or weakened -------------------------
    #
    # Counts, never text. Extraction quality is only improvable if its
    # decisions are countable, and a counter carrying a quote would put
    # transcript content into every log line.

    #: Floated, not settled. Never admitted.
    dropped_proposed: int = 0

    #: Somebody said "I will" and more than one person could have been
    #: speaking, so the owner was recorded as unknown instead of asserted.
    demoted_owner_untrusted: int = 0

    #: An observed statement that disagreed with a decided memory. Stored,
    #: but not allowed to close it.
    refused_to_close_decided: int = 0

    @property
    def total_written(self) -> int:
        return len(self.created) + len(self.updated) + len(self.conflicted)


class AdjudicationResult(BaseModel):
    """What one adjudication pass decided.

    Counts, not text. `held` and `overdue` are the two worth watching: a
    growing `overdue` means the rules are too strict for what extraction
    actually produces, and that is a prompt problem showing up as a number
    rather than as a user complaint.
    """

    promoted: list[str] = Field(default_factory=list)

    #: Still short-term, no rule matched yet. Not a rejection.
    held: int = 0

    #: Of those held, how many are past their deadline. Visible, never hidden.
    overdue: int = 0

    #: Rows that are short-term *and* closed - a combination the single
    #: terminal route cannot produce, since retiring a memory always archives
    #: it. This should always be zero. It is counted rather than ignored
    #: because the two fields could drift (a partial restore, a future writer
    #: that closes a row without archiving it), and a canary that reads zero
    #: every day is worth more than a guard nobody can see.
    inconsistent: int = 0

    #: Which rule promoted what, for auditing the mix.
    by_rule: dict[str, int] = Field(default_factory=dict)


class MemoryHit(BaseModel):
    """A search result: the memory plus why it matched."""

    memory: Memory
    score: float
    matched_terms: list[str] = Field(default_factory=list)
