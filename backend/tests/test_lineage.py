"""Following a chain of superseded facts to the one that is live.

See docs/OMI_ADOPTION_PLAN.md §A6 and `app/core/lineage.py`.
"""

from __future__ import annotations

from app.core.lineage import MAX_DEPTH, collapse, resolve_root_in


def test_a_live_row_resolves_to_itself() -> None:
    assert resolve_root_in("a", {"a": None}) == "a"


def test_a_chain_resolves_to_its_end() -> None:
    chain = {"a": "b", "b": "c", "c": None}
    assert all(resolve_root_in(start, chain) == "c" for start in chain)


def test_a_dangling_pointer_stops_at_the_last_row_we_can_see() -> None:
    """The successor is gone. The row we have beats an error."""
    assert resolve_root_in("a", {"a": "b"}) == "b"


def test_an_unknown_id_resolves_to_itself() -> None:
    assert resolve_root_in("ghost", {}) == "ghost"


def test_a_self_reference_terminates() -> None:
    assert resolve_root_in("a", {"a": "a"}) == "a"


def test_a_cycle_terminates_rather_than_hanging() -> None:
    """The reason this module has a visited set at all.

    No current writer can produce this - `superseded_by` is single-valued and
    only ever points backwards-to-forwards. Stored rows outlive the
    invariants of whatever wrote them, though, and the failure without a
    check is not a wrong answer but a hung request.
    """
    assert resolve_root_in("a", {"a": "b", "b": "a"}) == "a"


def test_every_entry_point_into_a_cycle_agrees() -> None:
    """The subtlety their comment is about.

    A -> B -> C -> B taken naively resolves to B from A and to C from C. One
    logical memory would then answer "which row are you" differently depending
    on which row you asked. The cycle's smallest id is the same from
    everywhere.
    """
    graph = {"a": "b", "b": "c", "c": "b"}
    answers = {resolve_root_in(start, graph) for start in graph}
    assert answers == {"b"}


def test_the_tail_is_not_included_in_the_representative() -> None:
    """"a" leads into the cycle but is not part of it, so it cannot win."""
    graph = {"a": "y", "y": "z", "z": "y"}
    assert resolve_root_in("a", graph) == "y"


def test_an_absurd_chain_terminates_too() -> None:
    graph = {str(i): str(i + 1) for i in range(MAX_DEPTH * 3)}
    resolved = resolve_root_in("0", graph)
    assert resolved in graph


def test_collapse_keeps_one_row_per_logical_memory() -> None:
    graph = {"v1": "v2", "v2": "v3", "v3": None, "other": None}
    assert collapse(["v1", "v2", "v3", "other"], graph) == ["v3", "other"]


def test_collapse_preserves_the_callers_order() -> None:
    """The caller ranked them. Collapsing is not re-ranking."""
    graph = {"a": None, "b": None, "c": None}
    assert collapse(["c", "a", "b"], graph) == ["c", "a", "b"]
