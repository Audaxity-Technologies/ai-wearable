"""The privacy lock, from the outside: what a locked phone can still get.

Two tests sweep every route the server has, so a route added next month is
covered on the day it is added.
"""

from __future__ import annotations

import base64
import datetime as dt
import re
from collections.abc import Iterator

import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from httpx import AsyncClient

from app.api.deps import resolve_user_id
from app.container import HIDEABLE, NOT_HIDEABLE
from app.core.security import create_access_token
from app.main import create_app
from app.models.domain import SessionStatus
from app.models.lock import LockState
from app.services import lock as lock_module
from app.services.lock import LockService, weak_pin
from app.services.notices import Notice
from tests.test_auth import auth_client, auth_container, auth_settings, register_and_login  # noqa: F401
from tests.test_ownership import _phone_call

PIN = "481926"
ME = "dev-user"

#: Everything that answers while locked. Adding to this is a decision about
#: what a stranger holding the phone may do; make it here, on purpose.
OPEN = {
    ("POST", "/v1/sessions"),
    ("POST", "/v1/sessions/import"),
    ("POST", "/v1/sessions/{session_id}/close"),
    ("POST", "/v1/ingest/audio"),
    ("GET", "/v1/notices"),
    ("POST", "/v1/devices"),
    ("POST", "/v1/account/erase"),
    ("GET", "/v1/lock"),
    ("POST", "/v1/lock/open"),
    ("POST", "/v1/lock/challenge"),
    ("POST", "/v1/lock/everywhere"),
}
#: Asks for no account at all, so the lock is not in question.
NO_ACCOUNT = {
    ("GET", "/v1/health"),
    ("POST", "/v1/auth/register"),
    ("POST", "/v1/auth/login"),
    ("GET", "/v1/integrations/google/callback"),
}


def routes(app) -> Iterator[tuple[str, str, object]]:  # noqa: ANN001
    """(method, full path, dependant) of every HTTP route."""

    def walk(items, prefix):  # noqa: ANN001, ANN202
        for route in items:
            if hasattr(route, "original_router"):
                yield from walk(
                    route.original_router.routes, prefix + route.include_context.prefix
                )
            elif getattr(route, "dependant", None) is not None and getattr(route, "methods", None):
                for method in route.methods:
                    yield method, prefix + route.path, route

    yield from walk(app.routes, "")


def _asks_who(dependant) -> bool:  # noqa: ANN001
    return dependant.call is resolve_user_id or any(map(_asks_who, dependant.dependencies))


async def turn_on(client: AsyncClient, pin: str = PIN) -> dict[str, str]:
    done = await client.post("/v1/lock/pin", json={"pin": pin})
    assert done.status_code == 200, done.text
    return {"X-Unlock": done.json()["token"]}


async def open_with(client: AsyncClient, **how) -> tuple[int, dict]:  # noqa: ANN003
    answer = await client.post("/v1/lock/open", json=how)
    return answer.status_code, answer.json()


@pytest.fixture
def clock(monkeypatch):  # noqa: ANN001, ANN201
    """Move the lock's clock forward."""
    real, ahead = lock_module.utc_now, [dt.timedelta()]
    monkeypatch.setattr(lock_module, "utc_now", lambda: real() + ahead[0])

    def forward(**by) -> None:  # noqa: ANN003
        ahead[0] += dt.timedelta(**by)

    return forward


# --- every route ---------------------------------------------------------------


def test_every_route_is_either_locked_or_listed_here(settings, container) -> None:
    found = list(routes(create_app(settings, container=container)))
    assert len(found) > 80
    opened = {(m, p) for m, p, r in found if getattr(r.endpoint, "open_while_locked", False)}
    assert opened == OPEN
    assert {(m, p) for m, p, r in found if not _asks_who(r.dependant)} == NO_ACCOUNT


async def test_nobody_reaches_another_accounts_records_by_id(client, container) -> None:
    session = await _phone_call(container)
    ids = [session.id, "g1"]
    for name in ("memories", "tasks", "actions", "utterances", "people"):
        ids += [row.id for row in await container.collections[name].list()][:1]
    before = {n: len(await c.list()) for n, c in container.collections.items() if n in HIDEABLE}
    for method, path, _ in routes(client._transport.app):  # noqa: SLF001
        if "{" not in path:
            continue
        for one in ids:
            url = re.sub(r"\{\w+\}", one, path)
            answer = await client.request(
                method, url, params={"user_id": "another"},
                json={"content": "changed", "text": "x", "question": "lab report", "private": True},
            )
            said = answer.text.lower()
            assert "slides" not in said and "will submit" not in said, (method, path)
    after = {n: len(await c.list(**({"user_id": ME} if n != "analyses" else {}))) for n, c in container.collections.items() if n in HIDEABLE}
    assert after == before


async def test_a_locked_phone_gets_nothing_from_any_route(client, container) -> None:
    session = await _phone_call(container)
    await turn_on(client)
    app = client._transport.app  # noqa: SLF001
    for method, path, _ in routes(app):
        if (method, path) in OPEN | NO_ACCOUNT:
            continue
        url = re.sub(r"\{\w+\}", session.id, path)
        answer = await client.request(method, url, json={})
        assert (answer.status_code, answer.json()["code"]) == (423, "locked"), (method, path)


async def test_recording_goes_on_while_locked_and_says_nothing_back(client, wav_bytes) -> None:
    await turn_on(client)
    opened = await client.post("/v1/sessions", json={"tz": "Asia/Kolkata", "title": "Clinic visit"})
    session_id = opened.json()["id"]
    sent = await client.post(
        "/v1/ingest/audio",
        files={"file": ("a.wav", wav_bytes, "audio/wav")},
        data={
            "segment_id": "11111111-1111-4111-8111-111111111111", "session_id": session_id,
            "seq": "0", "started_at": "2026-07-01T10:00:00+05:30", "duration_s": "1",
        },
    )
    assert sent.status_code in (200, 201, 202), sent.text
    closed = await client.post(f"/v1/sessions/{session_id}/close")
    assert closed.status_code == 200
    assert "Clinic" not in closed.text


def test_every_collection_is_decided_about(container) -> None:
    assert set(container.collections) == HIDEABLE | NOT_HIDEABLE
    assert not HIDEABLE & NOT_HIDEABLE


# --- the PIN -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("pin", "allowed"),
    [
        ("481926", True), ("112358", True), ("111111", False), ("123456", False),
        ("654321", False), ("890123", False), ("121212", False), ("123123", False),
        ("4819", False), ("48192a", False), ("४८१९२६", False), ("", False),
    ],
)
def test_pins_that_are_too_easy(pin: str, allowed: bool) -> None:
    assert (weak_pin(pin) is None) is allowed


async def test_the_pin_opens_it_and_a_wrong_one_does_not(client) -> None:
    await turn_on(client)
    assert (await client.get("/v1/tasks")).status_code == 423
    status, body = await open_with(client, pin="000001")
    assert (status, body["code"]) == (403, "wrong_unlock")
    status, body = await open_with(client, pin=PIN)
    assert status == 200 and body["failed_since"] == 1
    assert (await client.get("/v1/tasks", headers={"X-Unlock": body["token"]})).status_code == 200


async def test_guessing_gets_slower_and_then_the_pin_is_off(client, clock) -> None:
    await turn_on(client)
    for _ in range(4):
        assert (await open_with(client, pin="000001"))[0] == 403
    status, body = await open_with(client, pin="000001")
    assert status == 403 and "Wait" in body["message"]
    # Even the right one has to wait.
    assert (await open_with(client, pin=PIN))[0] == 429
    for _ in range(5):
        clock(hours=1)
        assert (await open_with(client, pin="000001"))[0] == 403
    clock(hours=1)
    status, body = await open_with(client, pin=PIN)
    assert (status, body["code"]) == (423, "locked") and "password" in body["message"]
    assert (await client.get("/v1/lock")).json()["pin_off"] is True


async def test_the_pin_is_not_in_the_store_in_any_guessable_form(client, container) -> None:
    from app.models.users import verify_password

    await turn_on(client)
    stored = await container.collections["locks"].get(ME)
    assert PIN not in stored.model_dump_json()
    # Somebody with the database and no server secret cannot test guesses.
    assert not verify_password(PIN, stored.pin_hash)


async def test_two_guesses_at_once_both_count(client, container) -> None:
    import asyncio

    await turn_on(client)
    await asyncio.gather(*(open_with(client, pin=f"00000{n}") for n in range(4)))
    assert (await container.lock_service._state(ME)).pin_failures == 4  # noqa: SLF001


# --- the token -----------------------------------------------------------------


async def test_an_open_lock_closes_by_itself(client, clock) -> None:
    headers = await turn_on(client)
    service: LockService = client._transport.app.state.container.lock_service  # noqa: SLF001
    first = await service.check(ME, headers["X-Unlock"])
    assert first.fresh
    clock(minutes=6)
    assert not (await service.check(ME, headers["X-Unlock"])).fresh
    # Renewed all day, it still ends twelve hours after the PIN was given.
    renewed = await client.post("/v1/lock/renew", headers=headers)
    later = {"X-Unlock": renewed.json()["token"]}
    assert not (await service.check(ME, later["X-Unlock"])).fresh
    clock(hours=12)
    assert await service.check(ME, later["X-Unlock"]) is None


async def test_locking_everywhere_ends_every_open_lock(client) -> None:
    headers = await turn_on(client)
    assert (await client.get("/v1/tasks", headers=headers)).status_code == 200
    assert (await client.post("/v1/lock/everywhere")).status_code == 204
    assert (await client.get("/v1/tasks", headers=headers)).status_code == 423


async def test_no_token_stands_in_for_another(client, container, settings) -> None:
    headers = await turn_on(client)
    login, _ = create_access_token(user_id=ME, secret=settings.jwt_secret, expires_minutes=5)
    assert (await client.get("/v1/tasks", headers={"X-Unlock": login})).status_code == 423
    from app.core.errors import AudaxityError
    from app.core.security import decode_access_token

    with pytest.raises(AudaxityError):
        decode_access_token(headers["X-Unlock"], secret=settings.jwt_secret)
    # Nor somebody else's.
    assert await container.lock_service.check("another", headers["X-Unlock"]) is None


async def test_the_big_things_ask_again(client, clock) -> None:
    headers = await turn_on(client)
    assert (await client.get("/v1/account/export", headers=headers)).status_code == 200
    clock(minutes=6)
    for method, url, body in (
        ("GET", "/v1/account/export", None),
        ("DELETE", "/v1/lock", None),
        ("POST", "/v1/lock/pin", {"pin": "739154"}),
        ("DELETE", "/v1/voice", None),
    ):
        answer = await client.request(method, url, headers=headers, json=body)
        assert (answer.status_code, answer.json()["code"]) == (423, "confirm_unlock"), url
    assert (await client.get("/v1/tasks", headers=headers)).status_code == 200


# --- the fingerprint -----------------------------------------------------------


def _phone_key():  # noqa: ANN202
    key = ec.generate_private_key(ec.SECP256R1())
    public = key.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)

    def sign(challenge: str) -> str:
        return base64.b64encode(key.sign(challenge.encode(), ec.ECDSA(hashes.SHA256()))).decode()

    return base64.b64encode(public).decode(), sign


async def test_a_fingerprint_opens_it_once_per_question(client) -> None:
    headers = await turn_on(client)
    public, sign = _phone_key()
    key = {"device_id": "phone", "public_key": public}
    assert (await client.post("/v1/lock/device", json=key)).status_code == 423
    assert (await client.post("/v1/lock/device", json=key, headers=headers)).status_code == 204
    assert (await client.get("/v1/lock", params={"device_id": "phone"})).json()["biometric"]

    asked = (await client.post("/v1/lock/challenge", json={"device_id": "phone"})).json()["challenge"]
    reply = {"device_id": "phone", "challenge": asked, "signature": sign(asked)}
    status, body = await open_with(client, **reply)
    assert status == 200
    assert (await client.get("/v1/tasks", headers={"X-Unlock": body["token"]})).status_code == 200
    # Played back, it is worth nothing.
    assert (await open_with(client, **reply))[0] == 403


async def test_a_fingerprint_from_elsewhere_is_refused(client, clock) -> None:
    headers = await turn_on(client)
    public, sign = _phone_key()
    await client.post("/v1/lock/device", json={"device_id": "phone", "public_key": public}, headers=headers)

    async def ask(device: str = "phone") -> str:
        return (await client.post("/v1/lock/challenge", json={"device_id": device})).json()["challenge"]

    _, stranger = _phone_key()
    asked = await ask()
    assert (await open_with(client, device_id="phone", challenge=asked, signature=stranger(asked)))[0] == 403
    asked = await ask("tablet")
    assert (await open_with(client, device_id="tablet", challenge=asked, signature=sign(asked)))[0] == 403
    assert (await open_with(client, device_id="phone", challenge="made up", signature=sign("made up")))[0] == 403
    asked = await ask()
    clock(minutes=3)
    assert (await open_with(client, device_id="phone", challenge=asked, signature=sign(asked)))[0] == 403
    # Somebody trying PINs does not keep the owner's finger out.
    for _ in range(5):
        await open_with(client, pin="000001")
    asked = await ask()
    assert (await open_with(client, device_id="phone", challenge=asked, signature=sign(asked)))[0] == 200


# --- the password --------------------------------------------------------------


async def test_a_forgotten_pin_is_replaced_with_the_password(auth_client) -> None:  # noqa: F811
    token = await register_and_login(auth_client)
    login = {"Authorization": f"Bearer {token}"}
    auth_client.headers.update(login)
    await turn_on(auth_client)
    assert (await open_with(auth_client, password="not this one"))[0] == 403
    from tests import test_auth

    password = next(
        m for m in re.findall(r'"password": "([^"]+)"', open(test_auth.__file__, encoding="utf-8").read())
    )
    status, body = await open_with(auth_client, password=password)
    assert status == 200, body
    fresh = {"X-Unlock": body["token"]}
    changed = await auth_client.post("/v1/lock/pin", json={"pin": "739154"}, headers=fresh)
    assert changed.status_code == 200
    assert (await open_with(auth_client, pin=PIN))[0] == 403
    assert (await open_with(auth_client, pin="739154"))[0] == 200
    # Deleting the account is not a quiet place to guess the password.
    for _ in range(5):
        assert (await auth_client.post("/v1/account/erase", json={"password": "wrong"})).status_code == 403
    assert (await auth_client.post("/v1/account/erase", json={"password": password})).status_code == 429


async def test_export_never_carries_the_lock(client) -> None:
    headers = await turn_on(client)
    copy = (await client.get("/v1/account/export", headers=headers)).text
    assert "pin_hash" not in copy and "scrypt" not in copy


# --- notifications -------------------------------------------------------------


async def test_notifications_say_nothing_while_the_lock_is_on(client, container) -> None:
    before = Notice(user_id=ME, kind="notes_ready", title="Notes ready", body="Clinic visit, 3 tasks")
    await container.collections["notices"].put(before)
    await turn_on(client)
    seen = await client.get("/v1/notices", params={"after": "2026-01-01T00:00:00Z"})
    assert seen.json()["notices"][0]["body"] == "Something is ready for you."
    assert "Clinic" not in seen.text


# --- private conversations -----------------------------------------------------


async def test_a_private_conversation_is_nowhere_but_the_private_screen(client, container) -> None:
    """Every GET there is, and Ask, and Live's own tools."""
    session = await _phone_call(container)
    app = client._transport.app  # noqa: SLF001
    headers = await turn_on(client)
    assert "lab report" in (await client.get("/v1/tasks", headers=headers)).text

    hide = f"/v1/lock/private/{session.id}"
    assert (await client.post(hide, json={"private": True}, headers=headers)).status_code == 204
    swept = 0
    for method, path, _ in routes(app):
        if method != "GET" or path == "/v1/account/export":
            continue  # A copy of everything is everything, and asks again.
        url = re.sub(r"\{\w+\}", session.id, path)
        for params in ({}, {"q": "lab report"}, {"date": dt.date.today().isoformat()}):
            answer = await client.get(url, headers=headers, params=params)
            if not answer.headers.get("content-type", "").startswith("application/json"):
                continue
            # The search box's own words come back; those are not a leak.
            text = answer.text.lower().replace('"query":"lab report"', "")
            assert "lab report" not in text and "slides" not in text, (path, params)
            swept += 1
    assert swept > 100
    asked = await client.post("/v1/ask", json={"question": "lab report", "text": "lab report"}, headers=headers)
    assert "submit" not in asked.text.lower()
    found = await container.retrieval_service.retrieve("lab report", user_id=ME, limit=6)
    assert found.is_empty

    # On the Private screen it is whole.
    listed = await client.get("/v1/lock/private", headers=headers)
    assert [s["id"] for s in listed.json()["sessions"]] == [session.id]
    shown = {**headers, "X-Show-Private": "1"}
    assert "lab report" in (await client.get(f"/v1/sessions/{session.id}/transcript", headers=shown)).text
    # And it comes back untouched.
    assert (await client.post(hide, json={"private": False}, headers=headers)).status_code == 204
    assert "lab report" in (await client.get("/v1/tasks", headers=headers)).text


async def test_reading_private_ones_needs_a_recent_proof(client, container, clock) -> None:
    session = await _phone_call(container)
    headers = await turn_on(client)
    await client.post(f"/v1/lock/private/{session.id}", json={"private": True}, headers=headers)
    clock(minutes=16)
    shown = {**headers, "X-Show-Private": "1"}
    assert (await client.get("/v1/tasks", headers=headers)).status_code == 200
    for url, how in (("/v1/lock/private", headers), (f"/v1/sessions/{session.id}", shown)):
        assert (await client.get(url, headers=how)).json()["code"] == "confirm_unlock"
    back = await client.post(f"/v1/lock/private/{session.id}", json={"private": False}, headers=headers)
    assert back.json()["code"] == "confirm_unlock"


async def test_private_needs_a_lock_and_your_own_conversation(client, container) -> None:
    session = await _phone_call(container)
    assert (await client.post(f"/v1/lock/private/{session.id}", json={"private": True})).status_code == 423
    headers = await turn_on(client)
    session.user_id = "another"
    await container.collections["sessions"].put(session)
    assert (
        await client.post(f"/v1/lock/private/{session.id}", json={"private": True}, headers=headers)
    ).status_code == 404


async def test_analysis_finishing_late_does_not_undo_private(client, container) -> None:
    session = await _phone_call(container)
    headers = await turn_on(client)
    stale = (await container.sessions_repo.get(session.id)).model_copy(deep=True)
    await client.post(f"/v1/lock/private/{session.id}", json={"private": True}, headers=headers)
    stale.title, stale.status = "Renamed by analysis", SessionStatus.READY
    await container.sessions_repo.put(stale)
    kept = await container.collections["sessions"].get(session.id)
    assert kept.private and kept.title == "Renamed by analysis"


async def test_erasing_reaches_private_conversations(client, container) -> None:
    from app.services.account import AccountService

    session = await _phone_call(container)
    headers = await turn_on(client)
    await client.post(f"/v1/lock/private/{session.id}", json={"private": True}, headers=headers)
    await AccountService(
        collections=container.collections, blobs=container.blobs, vectors=container.vectors
    ).erase(ME)
    for name in ("sessions", "utterances", "memories", "tasks", "actions", "locks"):
        assert await container.collections[name].list() == [], name


# --- live ----------------------------------------------------------------------


def test_a_live_talk_needs_the_lock_open(settings) -> None:
    from starlette.testclient import TestClient
    from starlette.websockets import WebSocketDisconnect

    from app.container import build_container
    from app.models.users import User

    built = build_container(settings)
    with TestClient(create_app(settings, container=built)) as http:
        user = User(email="a@example.com", password_hash="x", display_name="A")
        http.portal.call(built.users_repo.put, user)
        opened = http.portal.call(built.lock_service.set_pin, user.id, PIN)
        login, _ = create_access_token(
            user_id=user.id, secret=settings.jwt_secret, expires_minutes=5
        )
        for extra, code in (({}, 1008), ({"unlock": "x"}, 1008), ({"unlock": opened.token}, 1011)):
            with http.websocket_connect("/v1/live") as socket:
                socket.send_json({"token": login, **extra})
                with pytest.raises(WebSocketDisconnect) as closed:
                    socket.receive_text()
                # 1011: past the lock, and stopped only by there being no key.
                assert closed.value.code == code


def test_an_old_record_still_opens() -> None:
    assert LockState.model_validate({"user_id": ME}).enabled is False


async def test_the_lock_is_off_until_asked_for(client) -> None:
    found = (await client.get("/v1/lock")).json()
    assert (found["enabled"], found["unlocked"]) == (False, True)
    assert (await client.get("/v1/tasks")).status_code == 200


