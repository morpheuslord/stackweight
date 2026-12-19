from datetime import UTC, datetime, timedelta

import time_machine
from fastapi import FastAPI
from server_support.actors import client_for, make_actor, make_user, services, sign_in

from stackweight_server.auth.sessions import hash_token

PASSWORD = "correct horse battery staple"


async def test_session_token_stored_only_as_hash(app: FastAPI) -> None:
    actor = await make_actor(app)
    redis = services(app).redis
    keys = [k.decode() for k in await redis.keys("*")]
    assert all(actor.token not in k for k in keys)
    assert any(hash_token(actor.token) in k for k in keys)
    for key in keys:
        if await redis.type(key) == b"string":
            assert actor.token.encode() not in await redis.get(key)


async def test_idle_expiry(app: FastAPI) -> None:
    store = services(app).sessions
    with time_machine.travel(datetime(2026, 12, 1, 9, 0, tzinfo=UTC), tick=False) as clock:
        user = await make_user(app)
        token, _ = await store.create(user.id, "127.0.0.1", "pytest")
        clock.shift(timedelta(hours=11))
        assert await store.get(token) is not None  # refreshes the idle timer
        clock.shift(timedelta(hours=11))
        assert await store.get(token) is not None
        clock.shift(timedelta(hours=12, minutes=1))
        assert await store.get(token) is None
        assert await store.get(token) is None


async def test_absolute_expiry(app: FastAPI) -> None:
    store = services(app).sessions
    with time_machine.travel(datetime(2026, 12, 1, 9, 0, tzinfo=UTC), tick=False) as clock:
        user = await make_user(app)
        token, _ = await store.create(user.id, "127.0.0.1", "pytest")
        for _ in range(16):
            clock.shift(timedelta(hours=10))
            assert await store.get(token) is not None
        clock.shift(timedelta(hours=9))  # 7 days and 1 hour after creation
        assert await store.get(token) is None


async def test_revoke_all(app: FastAPI) -> None:
    store = services(app).sessions
    user = await make_user(app)
    other = await make_user(app)
    first, _ = await store.create(user.id, "127.0.0.1", "a")
    second, _ = await store.create(user.id, "127.0.0.1", "b")
    keep, _ = await store.create(other.id, "127.0.0.1", "c")
    await store.revoke_all(user.id)
    assert await store.get(first) is None
    assert await store.get(second) is None
    assert await store.get(keep) is not None


async def test_password_change_revokes_sessions(app: FastAPI) -> None:
    user = await make_user(app, "ada@example.com", password=PASSWORD)
    elsewhere = await sign_in(app, user)
    here = await sign_in(app, user)
    async with client_for(app, here) as http:
        bad = await http.post(
            "/api/v1/auth/password",
            json={"current_password": "wrong-password-x", "new_password": "a brand new secret"},
        )
        assert bad.status_code == 401
        short = await http.post(
            "/api/v1/auth/password",
            json={"current_password": PASSWORD, "new_password": "short"},
        )
        assert short.status_code == 422
        changed = await http.post(
            "/api/v1/auth/password",
            json={"current_password": PASSWORD, "new_password": "a brand new secret"},
        )
        assert changed.status_code == 200
        assert changed.json()["csrf_token"]
        # The caller gets a fresh session through the new cookies.
        assert (await http.get("/api/v1/auth/me")).status_code == 200
    async with client_for(app, elsewhere) as http:
        assert (await http.get("/api/v1/auth/me")).status_code == 401
    async with client_for(app, here) as http:
        assert (await http.get("/api/v1/auth/me")).status_code == 401
    async with client_for(app) as http:
        login = await http.post(
            "/api/v1/auth/login",
            json={"email": "ada@example.com", "password": "a brand new secret"},
        )
        assert login.status_code == 200
