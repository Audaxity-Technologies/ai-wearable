"""A bounded, read-only walk over an entity graph.

Pure, like `core/lineage.py`: it takes an adjacency callable and returns what
it found. No repository, no I/O, so the thing most likely to loop forever or
blow up on a dense node can be tested on its own.

Omi's bounds, adopted as given (`utils/memory/kg_graph_traversal.py`): two
hops, twenty-five edges per node, sixty triples. Their reasoning is the same
one that applies here - a traversal feeding a prompt must have a worst case,
and "however big the graph happens to be" is not one.

Cycle safety is not optional. `spoke_with` is symmetric and walked in both
directions, so Manan -> Pulkit -> Manan exists in any conversation with two
speakers. The lesson of `core/lineage.py` applies: the loop has to be written
so the data cannot hang the request.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import NamedTuple

#: How far from the starting node a walk may go.
MAX_HOPS = 2

#: Edges considered at a single node. A person in a hundred conversations
#: would otherwise dominate the whole budget from the first hop.
MAX_EDGES_PER_NODE = 25

#: Total edges returned by one walk.
MAX_TRIPLES = 60


class Step(NamedTuple):
    """One edge, as the walk sees it."""

    subject: str
    predicate: str
    object: str

    #: The node this step arrives at, which is the other end from the one we
    #: were standing on. Edges are walked in both directions: `owned_by`
    #: read backwards is "what does this person own", which is the question
    #: an entity page is asking.
    reached: str


class Walk(NamedTuple):
    steps: list[Step]
    nodes: list[str]
    hops: int
    fanout_truncated: bool
    budget_exhausted: bool


def walk(
    start: str,
    neighbours: Callable[[str], Iterable[Step]],
    *,
    max_hops: int = MAX_HOPS,
    max_edges_per_node: int = MAX_EDGES_PER_NODE,
    max_triples: int = MAX_TRIPLES,
) -> Walk:
    """Breadth-first from `start`, inside the three bounds.

    Breadth-first rather than depth-first so that when the budget runs out,
    what we have is everything near the entity rather than one long thread
    away from it. A truncated answer should still be the most relevant part
    of the answer.

    `neighbours` may return the same edge from both of its endpoints; each is
    emitted once, keyed on the triple itself.
    """
    if max_hops < 0 or max_triples <= 0:
        return Walk([], [start], 0, False, False)

    seen_nodes = {start}
    ordered_nodes = [start]
    seen_steps: set[tuple[str, str, str]] = set()
    steps: list[Step] = []

    fanout_truncated = False
    budget_exhausted = False
    hops_used = 0

    frontier = [start]
    for hop in range(max_hops):
        if not frontier:
            break
        next_frontier: list[str] = []

        for node in frontier:
            found = list(neighbours(node))
            if len(found) > max_edges_per_node:
                # Reported, not hidden. See `TraversalResult.truncated`.
                fanout_truncated = True
                found = found[:max_edges_per_node]

            for step in found:
                identity = (step.subject, step.predicate, step.object)
                if identity in seen_steps:
                    continue

                if len(steps) >= max_triples:
                    budget_exhausted = True
                    return Walk(
                        steps,
                        ordered_nodes,
                        hops_used,
                        fanout_truncated,
                        budget_exhausted,
                    )

                seen_steps.add(identity)
                steps.append(step)
                hops_used = hop + 1

                # The cycle guard. Without it two people who spoke to each
                # other are an infinite corridor.
                if step.reached not in seen_nodes:
                    seen_nodes.add(step.reached)
                    ordered_nodes.append(step.reached)
                    next_frontier.append(step.reached)

        frontier = next_frontier

    return Walk(steps, ordered_nodes, hops_used, fanout_truncated, budget_exhausted)
