"""Live conversation: the relay, the tools, and what it refuses."""

from __future__ import annotations

import asyncio
import base64
import datetime as dt
import json
from contextlib import asynccontextmanager

import pytest

from app.models.actions import ActionStatus
from app.models.users import User
from app.services.live import AlreadyTalking

USER = User(id="u1", email="a@b.c", password_hash="x", display_name="Manan", tz="Asia/Kolkata")


class FakeModel:
    """Speaks Gemini's protocol: ready, then a script, then silence."""

    def __init__(self, script: list[dict]) -> None:
        self.script = script
        self.sent: list[dict] = []

    async def send(self, raw: str) -> None:
        self.sent.append(json.loads(raw))

    async def recv(self) -> str:
        return json.dumps({"setupComplete": {}})

    async def __aiter__(self):
        for message in self.script:
            yield json.dumps(message)
        await asyncio.sleep(30)


async def talk(container, script, frames):
    model, out = FakeModel(script), []

    @asynccontextmanager
    async def connect():
        yield model

    async def receive():
        await asyncio.sleep(0.02)
        return frames.pop(0) if frames else None

    async def send(message):
        out.append(message)

    await container.live_service.converse(USER, receive, send, connect=connect)
    return model, out


async def test_audio_text_and_interruptions_are_relayed_both_ways(container):
    pcm = b"\x01\x02" * 10
    model, out = await talk(
        container,
        [
            {"serverContent": {"inputTranscription": {"text": "Kal kya hai?"}}},
            {"serverContent": {"modelTurn": {"parts": [
                {"inlineData": {"data": base64.b64encode(pcm).decode()}}]}}},
            {"serverContent": {"interrupted": True}},
            {"serverContent": {"turnComplete": True}},
        ],
        [b"\x00" * 320, '{"type": "done"}'],
    )
    assert pcm in out
    kinds = [m["type"] for m in out if isinstance(m, dict)]
    assert kinds == ["ready", "transcript", "interrupted", "turn_complete", "ended"]
    audio = model.sent[1]["realtimeInput"]["audio"]
    assert audio["mimeType"] == "audio/pcm;rate=16000"
    assert "Manan" in json.dumps(model.sent[0]["setup"]["systemInstruction"])


async def test_a_spoken_reminder_waits_for_approval(container):
    day = (dt.datetime.now(dt.UTC) + dt.timedelta(days=2)).date().isoformat()
    call = {"toolCall": {"functionCalls": [{
        "id": "c1", "name": "propose_reminder",
        "args": {"title": "Call the dentist", "date": day, "time": "14:00"}}]}}
    model, _ = await talk(container, [call], [b"\x00" * 320] * 4)
    reply = model.sent[-1]
    reply = next(m for m in model.sent if "toolResponse" in m)["toolResponse"]
    assert reply["functionResponses"][0]["id"] == "c1"
    [action] = await container.actions_repo.list(user_id="u1")
    assert action.status is ActionStatus.PROPOSED
    assert action.payload["time"] == "14:00"


async def test_tools_search_only_this_person_and_refuse_nonsense(container):
    tools = container.live_service.tools_for(USER)
    nothing, sources = await tools.call("search_memory", {"question": "Papa's surgery"})
    assert "Nothing found" in nothing["result"] and sources == []
    past = await tools.call("propose_reminder", {"title": "x", "date": "2020-01-01"})
    assert "passed" in past[0]["error"]
    assert "error" in (await tools.call("send_money", {}))[0]
    assert "error" in (await tools.call("propose_reminder", {"title": "x", "date": "kal"}))[0]
    assert await container.actions_repo.list(user_id="u1") == []


async def test_the_same_reminder_twice_in_a_talk_is_one(container):
    """It asked "shall I set it?", they answered, and it proposed it again."""
    tools = container.live_service.tools_for(USER)
    day = (dt.datetime.now(dt.UTC) + dt.timedelta(days=2)).date().isoformat()
    ask = {"title": "Call Rahul", "date": day, "time": "11:30"}
    await tools.call("propose_reminder", ask)
    await tools.call("propose_reminder", {**ask, "title": "call Rahul"})
    [action] = await container.actions_repo.list(user_id="u1")
    # Once decided, not again either.
    action.status = ActionStatus.EXECUTED
    await container.actions_repo.put(action)
    assert "already decided" in (await tools.call("propose_reminder", ask))[0]["result"]
    assert len(await container.actions_repo.list(user_id="u1")) == 1
    # Another hour is another reminder, and a no can become a yes.
    await tools.call("propose_reminder", {**ask, "time": "17:00"})
    assert len(await container.actions_repo.list(user_id="u1")) == 2
    action.status = ActionStatus.REJECTED
    await container.actions_repo.put(action)
    await tools.call("propose_reminder", ask)
    assert len(await container.actions_repo.list(user_id="u1")) == 3


async def test_one_conversation_at_a_time_and_the_claim_is_released(container):
    container.live_service._open.add("u1")  # noqa: SLF001
    with pytest.raises(AlreadyTalking):
        await talk(container, [], [])
    container.live_service._open.clear()  # noqa: SLF001
    await talk(container, [], [])
    assert not container.live_service._open  # noqa: SLF001


def test_the_socket_refuses_a_bad_token(settings):
    from fastapi.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect

    from app.main import create_app

    with TestClient(create_app(settings)) as http:
        with http.websocket_connect("/v1/live") as socket:
            socket.send_text('{"token": "nope"}')
            with pytest.raises(WebSocketDisconnect) as refused:
                socket.receive_text()
    assert refused.value.code == 1008
