"""Saving what you did not say.

The property that matters most is the one about where this material does
NOT go: the utterance index means "what was said", every citation in the
product rests on that, and a shared link filed alongside speech would
quietly break it.
"""

from __future__ import annotations

import datetime as dt

import pytest

from app.container import Container
from app.models.saved import SavedKind, classify, find_url

pytestmark = pytest.mark.anyio

TZ = "Asia/Kolkata"
USER = "dev-user"


# --- what a share actually looks like ------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("https://example.com/post", "https://example.com/post"),
        ("look at this https://example.com/a/b thanks", "https://example.com/a/b"),
        # Trailing punctuation belongs to the sentence, not the URL.
        ("read https://example.com/x.", "https://example.com/x"),
        ("see https://example.com/y, then call", "https://example.com/y"),
        ("no link here at all", None),
    ],
)
def test_the_url_is_found_inside_the_shared_text(
    text: str, expected: str | None
) -> None:
    """Android shares a link as plain text, usually with a comment around
    it. Both halves are worth keeping, so the URL is matched rather than
    the text being parsed as one."""
    assert find_url(text) == expected


def test_text_with_a_link_is_a_link_and_text_without_is_a_note() -> None:
    assert classify("https://example.com") is SavedKind.LINK
    assert classify("remember to ask about the lease") is SavedKind.TEXT


# --- saving ---------------------------------------------------------------


async def test_saving_a_link_keeps_the_whole_share(container: Container) -> None:
    item = await container.saved_service.save(
        "worth reading https://example.com/post",
        user_id=USER,
        tz=TZ,
        title="A post",
        source_app="Chrome",
    )

    assert item.kind is SavedKind.LINK
    assert item.url == "https://example.com/post"
    # The comment around the link survives: it is why the user sent it.
    assert item.text == "worth reading https://example.com/post"
    assert item.title == "A post"
    assert item.source_app == "Chrome"


async def test_the_headline_prefers_the_title(container: Container) -> None:
    titled = await container.saved_service.save(
        "https://example.com/a", user_id=USER, tz=TZ, title="The lease terms"
    )
    assert titled.headline == "The lease terms"

    untitled = await container.saved_service.save(
        "ask about the lease\nand the parking", user_id=USER, tz=TZ
    )
    assert untitled.headline == "ask about the lease"


async def test_the_same_link_twice_today_is_one_item(
    container: Container,
) -> None:
    """People share the same thing twice in a day constantly - to
    themselves, then in a reply. That is one act."""
    first = await container.saved_service.save(
        "https://example.com/post", user_id=USER, tz=TZ
    )
    second = await container.saved_service.save(
        "again: https://example.com/post", user_id=USER, tz=TZ, note="for Pulkit"
    )

    assert second.id == first.id
    # ...and what the user added the second time is kept, because the note
    # is the part they wrote rather than the part they forwarded.
    assert "for Pulkit" in second.note


async def test_the_same_link_next_week_is_a_new_item(
    container: Container,
) -> None:
    # Something coming back up a week later is the interesting part, and
    # collapsing it would lose the only signal in it.
    when = dt.datetime(2026, 11, 20, 10, 0, tzinfo=dt.UTC)
    first = await container.saved_service.save(
        "https://example.com/post", user_id=USER, tz=TZ, saved_at=when
    )
    later = await container.saved_service.save(
        "https://example.com/post",
        user_id=USER,
        tz=TZ,
        saved_at=when + dt.timedelta(days=7),
    )

    assert later.id != first.id


async def test_two_different_notes_are_two_items(container: Container) -> None:
    first = await container.saved_service.save("ask about the lease", user_id=USER, tz=TZ)
    second = await container.saved_service.save("book the dentist", user_id=USER, tz=TZ)
    assert first.id != second.id


async def test_blank_text_is_refused(container: Container) -> None:
    with pytest.raises(Exception):
        await container.saved_service.save("   ", user_id=USER, tz=TZ)


# --- the boundary this feature exists inside -----------------------------


async def test_saved_material_never_enters_the_utterance_index(
    container: Container,
) -> None:
    """The one property that must not regress.

    Every citation in this product rests on the utterance index meaning
    "what was said". A link somebody sent you is not speech, and filing it
    there would make a saved article quotable as something you said.
    """
    await container.saved_service.save(
        "https://example.com/post", user_id=USER, tz=TZ
    )

    rows, total = await container.utterance_service.query(user_id=USER)
    assert total == 0
    assert rows == []


async def test_saved_material_is_not_a_memory_either(
    container: Container,
) -> None:
    # `Memory` holds extracted facts with bi-temporal validity. A shared
    # article asserts nothing, so putting it there would mean inventing a
    # fact to hold it.
    await container.saved_service.save("ask about the lease", user_id=USER, tz=TZ)
    assert await container.memories_repo.list(user_id=USER) == []


async def test_another_users_item_is_reported_as_missing(
    container: Container,
) -> None:
    item = await container.saved_service.save(
        "https://example.com/post", user_id=USER, tz=TZ
    )
    assert await container.saved_service.get(item.id, user_id="somebody-else") is None
    assert not await container.saved_service.delete(item.id, user_id="somebody-else")


# --- over HTTP ------------------------------------------------------------


async def test_the_endpoint_saves_and_lists(client) -> None:
    created = await client.post(
        "/v1/saved",
        json={
            "text": "worth reading https://example.com/post",
            "title": "A post",
            "source_app": "Chrome",
        },
    )
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["kind"] == "link"
    assert body["url"] == "https://example.com/post"

    listed = await client.get("/v1/saved")
    assert listed.status_code == 200
    assert listed.json()["total"] == 1


async def test_an_empty_share_is_refused(client) -> None:
    response = await client.post("/v1/saved", json={"text": "   "})
    assert response.status_code == 422


async def test_an_enormous_share_is_refused_clearly(client) -> None:
    response = await client.post("/v1/saved", json={"text": "x" * 20_001})
    assert response.status_code == 413


async def test_deleting_removes_it(client) -> None:
    created = await client.post("/v1/saved", json={"text": "a note"})
    item_id = created.json()["id"]

    assert (await client.delete(f"/v1/saved/{item_id}")).status_code == 204
    assert (await client.get(f"/v1/saved/{item_id}")).status_code == 404
    assert (await client.delete(f"/v1/saved/{item_id}")).status_code == 404
