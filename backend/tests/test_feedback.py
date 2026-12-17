"""Feedback becomes preferences, and preferences reach the next prompt."""

from __future__ import annotations

from app.models.feedback import FeedbackTarget

ME = {"user_id": "u1"}


async def give(client, **body):
    body = {"target": "answer", "rating": "down", **body}
    return await client.post("/v1/feedback", params=ME, json=body)


async def learnt(client, user="u1"):
    rows = (await client.get("/v1/feedback/preferences", params={"user_id": user})).json()
    return [p["text"] for p in rows["preferences"]]


async def test_a_reason_and_a_note_each_teach_one_thing(client):
    receipt = (await give(client, reasons=["too_long"], note="Call me  Manu")).json()
    assert [p["key"] for p in receipt["learnt"]] == ["length", "note"]
    assert "Call me Manu" in await learnt(client)


async def test_liking_something_or_calling_it_wrong_teaches_no_style(client):
    await give(client, rating="up")
    await give(client, reasons=["wrong"])
    assert await learnt(client) == []


async def test_the_newest_word_on_length_wins(client):
    await give(client, reasons=["too_long"])
    await give(client, reasons=["too_short"])
    [only] = await learnt(client)
    assert "more detail" in only


async def test_changing_a_rating_takes_back_what_it_taught(client):
    first = (await give(client, reasons=["too_formal"])).json()
    await give(client, id=first["id"], rating="up")
    assert await learnt(client) == []


async def test_the_same_note_twice_is_kept_once(client):
    await give(client, note="No jargon")
    await give(client, note="no jargon")
    assert await learnt(client) == ["No jargon"]


async def test_a_preference_can_be_removed_but_only_by_its_owner(client):
    receipt = (await give(client, note="No jargon")).json()
    url = f"/v1/feedback/preferences/{receipt['learnt'][0]['id']}"
    assert (await client.delete(url, params={"user_id": "u2"})).status_code == 404
    other = await client.post(
        "/v1/feedback",
        params={"user_id": "u2"},
        json={"id": receipt["id"], "target": "answer", "rating": "up"},
    )
    assert other.status_code == 404
    assert await learnt(client, "u2") == []
    assert (await client.delete(url, params=ME)).status_code == 204
    assert await learnt(client) == []


async def test_only_the_right_kind_reaches_a_prompt(client, container):
    service = container.feedback_service
    assert await service.prompt_block("u1", FeedbackTarget.ANSWER) == ""
    await give(client, note="Answer in Hindi")
    await give(client, target="draft", note="Open with Namaste")
    answers = await service.prompt_block("u1", FeedbackTarget.ANSWER)
    assert "Answer in Hindi" in answers
    assert "Namaste" not in answers
    assert "never override" in answers


async def test_the_next_answer_carries_it(client, container, llm):
    from datetime import UTC, datetime

    from app.models.memory import Memory

    await container.memories_repo.put(
        Memory(
            user_id="u1",
            kind="project",
            key="project:wearable prototype",
            name="Wearable prototype",
            content="The wearable prototype uses an ESP32 board.",
            source_session_ids=["s1"],
            first_seen=datetime.now(UTC),
            last_seen=datetime.now(UTC),
        )
    )
    await give(client, reasons=["too_long"])
    await client.post(
        "/v1/ask", params=ME, json={"question": "What board does the wearable prototype use?"}
    )
    assert "Keep it short" in llm.calls[-1][1]
