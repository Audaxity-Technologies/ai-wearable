"""The three derived reads, wired together."""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.anyio


async def test_noticings_answers_for_an_empty_account(client) -> None:
    # A new account has nothing to notice, and must say so rather than
    # erroring or inventing an onboarding nag.
    response = await client.get("/v1/noticings")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["noticings"] == []
    assert body["considered"] == 0


async def test_the_cap_cannot_be_raised_without_limit(client) -> None:
    # The cap is the feature; a client must not be able to ask for 500.
    assert (await client.get("/v1/noticings", params={"limit": 500})).status_code == 422
    assert (await client.get("/v1/noticings", params={"limit": 0})).status_code == 422


async def test_the_week_answers_with_nothing_recorded(client) -> None:
    response = await client.get("/v1/review/week")
    assert response.status_code == 200, response.text
    body = response.json()
    assert len(body["days"]) == 7
    assert body["recorded_s"] == 0
    # Said plainly, because every number is only as good as the capture.
    assert body["caveat"]


async def test_a_brief_for_an_unknown_person_is_a_404(client) -> None:
    response = await client.get("/v1/people/nobody/brief")
    assert response.status_code == 404
