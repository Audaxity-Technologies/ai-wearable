"""The bounded walk, on its own. See docs/OMI_ADOPTION_PLAN.md §A5."""

from __future__ import annotations

from app.core.traversal import (
    MAX_EDGES_PER_NODE,
    MAX_HOPS,
    MAX_TRIPLES,
    Step,
    walk,
)


def table(edges: dict[str, list[Step]]):
    return lambda node: edges.get(node, [])


def both(subject: str, predicate: str, obj: str) -> dict[str, list[Step]]:
    """One edge, readable from either end."""
    return {
        subject: [Step(subject, predicate, obj, obj)],
        obj: [Step(subject, predicate, obj, subject)],
    }


def test_a_lone_node_has_nothing_to_say() -> None:
    found = walk("person:manan", table({}))
    assert found.steps == []
    assert found.nodes == ["person:manan"]
    assert found.hops == 0
    assert not found.fanout_truncated


def test_one_edge_is_one_step() -> None:
    found = walk("person:manan", table(both("person:manan", "spoke_with", "person:pulkit")))
    assert len(found.steps) == 1
    assert found.steps[0].reached == "person:pulkit"
    assert found.nodes == ["person:manan", "person:pulkit"]
    assert found.hops == 1


def test_an_edge_is_walked_backwards_too() -> None:
    """`owned_by` read from the person's end is "what do they own", which is
    the question an entity page asks."""
    found = walk("person:pulkit", table(both("fact:x:y", "owned_by", "person:pulkit")))
    assert len(found.steps) == 1
    assert found.steps[0].reached == "fact:x:y"


def test_two_people_who_spoke_to_each_other_terminate() -> None:
    """The cycle guard, and the reason it exists: `spoke_with` is symmetric
    and walked both ways, so every two-speaker conversation is a loop."""
    found = walk(
        "person:a", table(both("person:a", "spoke_with", "person:b"))
    )
    assert len(found.steps) == 1
    assert found.nodes == ["person:a", "person:b"]


def test_a_ring_of_nodes_terminates() -> None:
    edges: dict[str, list[Step]] = {}
    ring = [f"person:{c}" for c in "abcd"]
    for i, node in enumerate(ring):
        nxt = ring[(i + 1) % len(ring)]
        edges.setdefault(node, []).append(Step(node, "spoke_with", nxt, nxt))
        edges.setdefault(nxt, []).append(Step(node, "spoke_with", nxt, node))
    found = walk("person:a", table(edges), max_hops=10)
    assert len(found.steps) == 4
    assert sorted(found.nodes) == sorted(ring)


def test_the_walk_stops_at_the_hop_limit() -> None:
    chain = {
        "a": [Step("a", "about", "b", "b")],
        "b": [Step("b", "about", "c", "c")],
        "c": [Step("c", "about", "d", "d")],
    }
    found = walk("a", table(chain), max_hops=2)
    assert [s.reached for s in found.steps] == ["b", "c"]
    assert "d" not in found.nodes
    assert found.hops == 2


def test_zero_hops_returns_the_node_and_nothing_else() -> None:
    found = walk("a", table({"a": [Step("a", "about", "b", "b")]}), max_hops=0)
    assert found.steps == []
    assert found.nodes == ["a"]


def test_a_dense_node_is_capped_and_says_so() -> None:
    """A person in a hundred conversations would otherwise eat the whole
    budget on the first hop."""
    busy = {
        "person:manan": [
            Step("person:manan", "spoke_with", f"person:{i}", f"person:{i}")
            for i in range(MAX_EDGES_PER_NODE + 10)
        ]
    }
    found = walk("person:manan", table(busy))
    assert len(found.steps) == MAX_EDGES_PER_NODE
    assert found.fanout_truncated


def test_the_triple_budget_is_reported_not_hidden() -> None:
    """A caller that cannot tell a complete answer from a truncated one will
    present a truncated one as complete."""
    wide = {
        "hub": [
            Step("hub", "about", f"n{i}", f"n{i}")
            for i in range(MAX_EDGES_PER_NODE)
        ]
    }
    for i in range(MAX_EDGES_PER_NODE):
        wide[f"n{i}"] = [
            Step(f"n{i}", "about", f"n{i}_{j}", f"n{i}_{j}") for j in range(20)
        ]
    found = walk("hub", table(wide))
    assert len(found.steps) == MAX_TRIPLES
    assert found.budget_exhausted
    # Never more than the budget, whatever the shape of the graph.
    assert len(found.steps) <= MAX_TRIPLES


def test_the_same_edge_from_both_ends_is_emitted_once() -> None:
    found = walk(
        "a",
        table({
            "a": [Step("a", "about", "b", "b")],
            "b": [Step("a", "about", "b", "a")],
        }),
        max_hops=3,
    )
    assert len(found.steps) == 1


def test_breadth_first_keeps_the_near_things() -> None:
    """When the budget runs out, what is left should be what is closest."""
    edges = {
        "start": [
            Step("start", "about", "near1", "near1"),
            Step("start", "about", "near2", "near2"),
        ],
        "near1": [Step("near1", "about", "far", "far")],
    }
    found = walk("start", table(edges), max_triples=2)
    reached = {s.reached for s in found.steps}
    assert reached == {"near1", "near2"}
    assert "far" not in reached


def test_the_bounds_are_the_published_ones() -> None:
    """Omi's figures, adopted as given."""
    assert (MAX_HOPS, MAX_EDGES_PER_NODE, MAX_TRIPLES) == (2, 25, 60)
