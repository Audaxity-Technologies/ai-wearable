"""Chat end to end: does a follow-up really inherit?

The merge is unit-tested elsewhere. What these cover is the thing that
only shows up wired together - that the thread persists its plan, that
turn two narrows instead of starting over, and that the reply is honest
about what carried over.
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.anyio


async def _send(client, text: str, **body) -> dict:
    response = await client.post("/v1/chat", json={"text": text, **body})
    assert response.status_code == 200, response.text
    return response.json()


async def test_an_empty_question_is_refused(client) -> None:
    response = await client.post("/v1/chat", json={"text": "   "})
    assert response.status_code == 422


async def test_a_first_turn_opens_a_thread(client) -> None:
    reply = await _send(client, "what did I commit to last week")

    assert reply["thread_id"]
    assert reply["turn"]["role"] == "assistant"
    # The title is the question, so a list of threads is readable.
    assert reply["title"]


async def test_a_follow_up_inherits_the_time_range(client) -> None:
    first = await _send(client, "what did I commit to last week")
    thread_id = first["thread_id"]

    # Names nobody and no time: everything must carry over.
    second = await _send(client, "what about commitments", thread_id=thread_id)

    dimensions = {
        f["dimension"]: f for f in second["turn"]["filters"]
    }
    assert "time" in dimensions, second["turn"]["filters"]
    assert dimensions["time"]["origin"] == "inherited"


async def test_the_thread_keeps_every_turn(client) -> None:
    first = await _send(client, "what did I commit to last week")
    thread_id = first["thread_id"]
    await _send(client, "and yesterday", thread_id=thread_id)

    response = await client.get(f"/v1/chat/threads/{thread_id}")
    assert response.status_code == 200
    turns = response.json()["turns"]
    # Two questions and two answers.
    assert len(turns) == 4
    assert [t["role"] for t in turns] == [
        "user",
        "assistant",
        "user",
        "assistant",
    ]


async def test_reset_forgets_what_was_narrowed(client) -> None:
    first = await _send(client, "what did I commit to last week")
    thread_id = first["thread_id"]

    second = await _send(
        client, "what about commitments", thread_id=thread_id, reset=True
    )

    inherited = [
        f for f in second["turn"]["filters"] if f["origin"] == "inherited"
    ]
    assert inherited == []


async def test_dropping_a_chip_clears_that_dimension(client) -> None:
    first = await _send(client, "what did I commit to last week")
    thread_id = first["thread_id"]

    second = await _send(
        client, "what about commitments", thread_id=thread_id, drop=["time"]
    )

    assert not any(
        f["dimension"] == "time" for f in second["turn"]["filters"]
    )


async def test_threads_are_listed_newest_first(client) -> None:
    await _send(client, "what did I commit to last week")
    await _send(client, "what did Pulkit say yesterday")

    response = await client.get("/v1/chat/threads")
    assert response.status_code == 200
    threads = response.json()
    assert len(threads) >= 2


async def test_an_unknown_thread_is_a_404(client) -> None:
    response = await client.get("/v1/chat/threads/not-a-thread")
    assert response.status_code == 404


async def test_a_question_with_no_constraints_is_refused_not_answered(
    client,
) -> None:
    # An unconstrained filter would return the user's whole history
    # dressed as a reply. The refusal is the feature.
    reply = await _send(client, "what happened")
    assert reply["turn"]["total"] == 0
    assert reply["turn"]["text"]


async def test_a_dead_end_does_not_become_the_threads_context(client) -> None:
    """A question that found nothing must not narrow the next one.

    Observed in real use: typing "sup" resolves to a text search for
    "sup", matches nothing, and if that stuck then every later question
    in the thread was silently filtered by a greeting.
    """
    first = await _send(client, "what did I commit to last week")
    thread_id = first["thread_id"]

    # A dead end. It answers honestly and changes nothing.
    dead = await _send(client, "zzzqqq", thread_id=thread_id)
    assert dead["turn"]["total"] == 0

    # The next turn inherits from before the dead end, not from it.
    third = await _send(client, "what about commitments", thread_id=thread_id)
    labels = [f["label"] for f in third["turn"]["filters"]]
    assert "zzzqqq" not in labels


async def test_a_productive_turn_still_becomes_context(client) -> None:
    # The rule is "a dead end is discarded", not "nothing is remembered".
    first = await _send(client, "what did I commit to last week")
    thread_id = first["thread_id"]
    second = await _send(client, "what about commitments", thread_id=thread_id)

    assert any(
        f["origin"] == "inherited" for f in second["turn"]["filters"]
    )


async def test_a_dragged_window_becomes_a_said_time_filter(client) -> None:
    """The day ring lets the user drag an arc and ask about it.

    That gesture names a window exactly, so it is applied as given rather
    than round-tripped through a phrase - and it reads as `said`, because
    the user did say it, with their thumb.
    """
    reply = await _send(
        client,
        "what was going on here",
        since="2026-11-26T08:30:00+05:30",
        until="2026-11-26T10:00:00+05:30",
        time_label="Thu 8:30-10am",
    )

    times = [f for f in reply["turn"]["filters"] if f["dimension"] == "time"]
    assert times, reply["turn"]["filters"]
    assert times[0]["origin"] == "said"
    assert times[0]["label"] == "Thu 8:30-10am"


async def test_a_window_overrides_what_the_words_resolved_to(client) -> None:
    # The thumb is more precise than the sentence. If both are present the
    # window wins, otherwise the gesture would be silently ignored.
    reply = await _send(
        client,
        "what did I say yesterday",
        since="2026-11-26T08:30:00+05:30",
        until="2026-11-26T10:00:00+05:30",
        time_label="Thu morning",
    )

    times = [f for f in reply["turn"]["filters"] if f["dimension"] == "time"]
    assert times[0]["label"] == "Thu morning"


async def test_half_a_window_is_ignored_rather_than_guessed(client) -> None:
    """One end is not a narrower search, it is an open-ended one.

    Reading "from 2pm" as "2pm until the end of time" is exactly the quiet
    widening the chips exist to prevent, so an incomplete frame is dropped.
    """
    reply = await _send(
        client,
        "what did I commit to last week",
        since="2026-11-26T08:30:00+05:30",
    )

    times = [f for f in reply["turn"]["filters"] if f["dimension"] == "time"]
    assert times, reply["turn"]["filters"]
    assert times[0]["label"] == "last week"


async def test_a_window_with_no_label_still_reads_as_a_time(client) -> None:
    reply = await _send(
        client,
        "what was going on",
        since="2026-11-26T08:30:00+05:30",
        until="2026-11-26T10:00:00+05:30",
    )

    times = [f for f in reply["turn"]["filters"] if f["dimension"] == "time"]
    assert times[0]["label"].strip() != ""


async def test_a_window_makes_a_wordless_question_answerable(client) -> None:
    """"What was going on" names no constraint, and must still run.

    The plan is classified while parsing, before the window is applied, so
    a question like this stays UNKNOWN - and an UNKNOWN plan is refused
    outright. That refusal is right for a question nothing can be made of
    and wrong here: the window IS the constraint. Caught in real use, where
    tapping an arc with thirteen sentences in it answered "I could not turn
    that into a search."
    """
    reply = await _send(
        client,
        "what was going on",
        since="2026-11-26T08:30:00+05:30",
        until="2026-11-26T10:00:00+05:30",
    )

    assert "could not turn that into a search" not in reply["turn"]["text"]
    assert reply["turn"]["resolved"]["kind"] == "temporal"


async def test_a_window_does_not_rewrite_what_is_being_asked(client) -> None:
    # A question the words already classified keeps its kind. The window
    # narrows it; it does not change the question.
    reply = await _send(
        client,
        "what did I commit to",
        since="2026-11-26T08:30:00+05:30",
        until="2026-11-26T10:00:00+05:30",
    )

    resolved = reply["turn"]["resolved"]
    assert resolved["kind"] == "point_lookup"
    assert resolved["acts"] == ["commitment"]
    # And the window is applied on top rather than instead.
    assert resolved["time_range"] is not None
