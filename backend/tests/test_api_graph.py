"""Entity pages over HTTP. See docs/OMI_ADOPTION_PLAN.md §A5."""

from __future__ import annotations

from httpx import AsyncClient

from app.container import Container
from app.services.llm.fake_driver import DEFAULT_ANALYSIS
from tests.test_api_memory import record


async def test_a_recorded_conversation_produces_a_graph(
    client: AsyncClient, container: Container, wav_bytes: bytes
) -> None:
    await record(client, container, wav_bytes)

    edges = await container.graph_edges_repo.list(user_id="dev-user")
    assert edges, "recording a conversation should leave edges behind"
    assert all(edge.memory_ids for edge in edges)


async def test_an_entity_page_answers_for_a_person(
    client: AsyncClient, container: Container, wav_bytes: bytes
) -> None:
    await record(client, container, wav_bytes)

    name = DEFAULT_ANALYSIS["participants"][0]["name"]
    response = await client.get(
        "/v1/graph/entity",
        params={"user_id": "dev-user", "key": f"person:{name.lower()}"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["kind"] == "person"
    assert "related" in body and "facts" in body


async def test_traversal_reports_whether_it_was_truncated(
    client: AsyncClient, container: Container, wav_bytes: bytes
) -> None:
    await record(client, container, wav_bytes)

    name = DEFAULT_ANALYSIS["participants"][0]["name"]
    response = await client.get(
        "/v1/graph/traverse",
        params={"user_id": "dev-user", "key": f"person:{name.lower()}"},
    )
    assert response.status_code == 200
    body = response.json()
    assert body["fanout_truncated"] is False
    assert body["budget_exhausted"] is False
    assert body["hops"] <= 2


async def test_the_hop_limit_is_enforced_at_the_edge(
    client: AsyncClient,
) -> None:
    """Asking for more hops than the bound allows is refused, not silently
    clamped: a caller that thinks it got five hops would believe a partial
    answer was exhaustive."""
    response = await client.get(
        "/v1/graph/traverse",
        params={"user_id": "dev-user", "key": "person:manan", "hops": 5},
    )
    assert response.status_code == 422


async def test_rebuilding_is_safe_to_run_at_any_time(
    client: AsyncClient, container: Container, wav_bytes: bytes
) -> None:
    await record(client, container, wav_bytes)
    before = len(await container.graph_edges_repo.list(user_id="dev-user"))

    response = await client.post(
        "/v1/graph/rebuild", params={"user_id": "dev-user"}
    )
    assert response.status_code == 200
    assert response.json()["edges"] == before


async def test_one_users_entity_page_is_not_anothers(
    client: AsyncClient, container: Container, wav_bytes: bytes
) -> None:
    await record(client, container, wav_bytes)

    name = DEFAULT_ANALYSIS["participants"][0]["name"]
    response = await client.get(
        "/v1/graph/entity",
        params={"user_id": "someone-else", "key": f"person:{name.lower()}"},
    )
    assert response.status_code == 200
    assert response.json()["related"] == []
