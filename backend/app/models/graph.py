"""An entity graph whose edges cite the conversations that assert them.

This is the answer to "how do we link conversations". Not embeddings: a graph
over the keys memory already uses. `Memory.key` is `person:manan`,
`project:investor pitch`, `fact:investor pitch:send the forms` - those strings
are already node names, so the graph needs no new identity scheme, and a
relation between two of them is an edge.

The rule that makes it trustworthy is Omi's, from
`utils/memory/graph_enrichment.py`: a model "may plan an edge", but the writer
"never writes graph documents directly and never parses model output". Here
every edge is derived from fields that have already been validated - a
project name, an owner with evidence behind it, who was speaking - so a triple
can always be traced to the conversation that produced it, and a model's
guess can never become one.
"""

from __future__ import annotations

import datetime as dt
import re
from enum import StrEnum

from pydantic import BaseModel, Field

from app.models.domain import StoredModel

#: Omi's predicate rule, adopted verbatim. Lower snake case, no leading digit,
#: no trailing underscore. A predicate is part of the stored shape, so a typo
#: becomes a second relation nobody queries.
PREDICATE_PATTERN = re.compile(r"^[a-z][a-z0-9]*(?:_[a-z0-9]+)*$")


def is_predicate(value: str) -> bool:
    return bool(PREDICATE_PATTERN.fullmatch(value))


class Predicate(StrEnum):
    """The closed set of relations we can derive without reading model prose.

    Deliberately small. Each one is a restatement of a field we already store
    and have already checked; there is no predicate here that requires
    believing a sentence.
    """

    #: A fact belongs to a project. From `attributes["project"]`.
    ABOUT = "about"

    #: A fact's owner. Only ever written when the owner carries attribution
    #: evidence, so `OwnerEvidence` governs the graph too and a guessed owner
    #: cannot become a citable triple.
    OWNED_BY = "owned_by"

    #: A person has work on a project. Implied by the two above together,
    #: and stored in its own right because "what is Pulkit on?" should not
    #: require a join at read time.
    WORKS_ON = "works_on"

    #: Two people spoke in the same conversation. Symmetric, so it is stored
    #: once in sorted order and walked in both directions.
    SPOKE_WITH = "spoke_with"


class EdgePlan(BaseModel):
    """A proposed edge: the only thing `GraphService` will accept.

    Their typed-plan rule. Derivation returns these and nothing else, so the
    code that writes rows cannot be handed a free-form dict, and the
    derivation can be tested as a pure function with no repository at all.
    """

    model_config = {"frozen": True}

    subject_key: str
    predicate: Predicate
    object_key: str

    #: The memory rows that assert this edge. Never empty: an edge with no
    #: evidence is exactly what this design exists to prevent.
    memory_ids: tuple[str, ...] = ()
    session_ids: tuple[str, ...] = ()

    @property
    def edge_key(self) -> str:
        return f"{self.subject_key}|{self.predicate.value}|{self.object_key}"


class GraphEdge(StoredModel):
    """One stored relation, with its citations."""

    user_id: str
    subject_key: str
    predicate: str
    object_key: str

    #: Stable identity, so a re-mention updates one row rather than adding a
    #: parallel one.
    edge_key: str = ""

    #: Every memory that has asserted this, and every conversation they came
    #: from. This is the citation: a triple that cannot be traced back to a
    #: conversation should not be shown to anybody.
    memory_ids: list[str] = Field(default_factory=list)
    session_ids: list[str] = Field(default_factory=list)

    mention_count: int = 1
    first_seen: dt.datetime | None = None
    last_seen: dt.datetime | None = None

    @property
    def cited(self) -> bool:
        return bool(self.memory_ids)


class Triple(BaseModel):
    """An edge as it is read, with its evidence attached."""

    subject: str
    predicate: str
    object: str
    memory_ids: list[str] = Field(default_factory=list)
    session_ids: list[str] = Field(default_factory=list)
    mention_count: int = 1

    @property
    def text(self) -> str:
        return f"{self.subject} {self.predicate} {self.object}"


class TraversalResult(BaseModel):
    """What a bounded walk found, and what it had to leave out.

    The limits are reported rather than applied silently. A caller that cannot
    tell a complete answer from a truncated one will eventually present a
    truncated one as complete.
    """

    start: str
    triples: list[Triple] = Field(default_factory=list)
    nodes: list[str] = Field(default_factory=list)
    hops: int = 0

    #: A node had more edges than `MAX_EDGES_PER_NODE`.
    fanout_truncated: bool = False
    #: `MAX_TRIPLES` was reached before the walk finished.
    budget_exhausted: bool = False

    @property
    def truncated(self) -> bool:
        return self.fanout_truncated or self.budget_exhausted


class RelatedItem(BaseModel):
    """A row on an entity page."""

    key: str
    predicate: str
    name: str = ""
    content: str = ""
    layer: str = ""
    session_ids: list[str] = Field(default_factory=list)


class EntityPage(BaseModel):
    """Everything we can say about one entity, with its receipts.

    A projection over the graph and the memory ledger, capped. Omi caps at 30
    related items and 20 fact lookups; both are kept.
    """

    key: str
    kind: str = ""
    name: str = ""

    #: Direct neighbours, nearest first.
    related: list[RelatedItem] = Field(default_factory=list)

    #: The memories that mention this entity directly.
    facts: list[str] = Field(default_factory=list)

    #: Conversations this entity appears in, newest first.
    session_ids: list[str] = Field(default_factory=list)

    edge_count: int = 0
    truncated: bool = False
