from datetime import UTC, datetime, timedelta

import pyotp
from fastapi import FastAPI
from server_support.actors import client_for, make_user, services

from stackweight_server.auth.crypto import SecretBox
from stackweight_server.auth.sessions import _SESSION_KEY, SessionData, hash_token
from stackweight_server.db.models import User

PASSWORD = "correct horse battery staple"
LOGIN = "/api/v1/auth/login"


def _cookie(response: object, name: str) -> str:
    cookies = response.headers.get_list("set-cookie")  # type: ignore[attr-defined]
    return next(c for c in cookies if c.startswith(f"{name}="))


def _token(response: object) -> str:
    return _cookie(response, "sw_session").split(";", 1)[0].split("=", 1)[1]


async def _age(app: FastAPI, token: str, *, created: timedelta, idle: timedelta) -> None:
    """Move a stored session back in time."""
    redis = services(app).redis
    key = _SESSION_KEY + hash_token(token)
    data = SessionData.model_validate_json(await redis.get(key))
    now = datetime.now(UTC)
    data.created_at, data.last_seen_at = now - created, now - idle
    await redis.set(key, data.model_dump_json())


async def test_default_sign_in_uses_browser_session_cookies(app: FastAPI) -> None:
    await make_user(app, "ada@example.com", password=PASSWORD)
    async with client_for(app) as http:
        response = await http.post(LOGIN, json={"email": "ada@example.com", "password": PASSWORD})
    assert response.status_code == 200, response.text
    for name in ("sw_session", "sw_csrf"):
        cookie = _cookie(response, name).lower()
        assert "max-age" not in cookie and "expires" not in cookie
        assert "secure" in cookie and "samesite=lax" in cookie
    data = await services(app).sessions.get(_token(response))
    assert data is not None and data.remember is False


async def test_remember_sets_persistent_cookies(app: FastAPI) -> None:
    await make_user(app, "ada@example.com", password=PASSWORD)
    async with client_for(app) as http:
        response = await http.post(
            LOGIN, json={"email": "ada@example.com", "password": PASSWORD, "remember": True}
        )
        config = await http.get("/api/v1/auth/config")
    assert response.status_code == 200, response.text
    for name in ("sw_session", "sw_csrf"):
        assert f"Max-Age={30 * 86400}" in _cookie(response, name)
    data = await services(app).sessions.get(_token(response))
    assert data is not None and data.remember is True
    assert config.json()["remember_days"] == 30


async def test_idle_timeout_ends_only_sessions_that_are_not_remembered(app: FastAPI) -> None:
    user = await make_user(app, "ada@example.com")
    store = services(app).sessions
    plain, _ = await store.create(user.id, "127.0.0.1", "pytest")
    kept, _ = await store.create(user.id, "127.0.0.1", "pytest", remember=True)
    for token in (plain, kept):
        await _age(app, token, created=timedelta(days=2), idle=timedelta(hours=13))
    assert await store.get(plain) is None
    assert await store.get(kept) is not None
    await _age(app, kept, created=timedelta(days=30, seconds=1), idle=timedelta(0))
    assert await store.get(kept) is None


async def test_plain_sessions_keep_the_absolute_lifetime(app: FastAPI) -> None:
    user = await make_user(app, "ada@example.com")
    store = services(app).sessions
    token, _ = await store.create(user.id, "127.0.0.1", "pytest")
    await _age(app, token, created=timedelta(days=7, seconds=1), idle=timedelta(0))
    assert await store.get(token) is None


async def test_second_step_keeps_the_choice(app: FastAPI) -> None:
    user = await make_user(app, "ada@example.com", password=PASSWORD)
    secret = pyotp.random_base32()
    async with services(app).sessionmaker() as db:
        row = await db.get(User, user.id)
        assert row is not None
        row.totp_secret_enc = SecretBox(services(app).settings.fernet_keys).seal(secret.encode())
        row.totp_enabled = True
        await db.commit()
    body = {"email": "ada@example.com", "password": PASSWORD, "remember": True}
    async with client_for(app) as http:
        challenge = (await http.post(LOGIN, json=body)).json()
        done = await http.post(
            "/api/v1/auth/mfa/totp/verify",
            json={"mfa_token": challenge["mfa_token"], "code": pyotp.TOTP(secret).now()},
        )
        assert done.status_code == 200, done.text
        assert f"Max-Age={30 * 86400}" in _cookie(done, "sw_session")
        body["remember"] = False
        challenge = (await http.post(LOGIN, json=body)).json()
        overridden = await http.post(
            "/api/v1/auth/mfa/totp/verify",
            json={
                "mfa_token": challenge["mfa_token"],
                "code": pyotp.TOTP(secret).at(datetime.now(UTC) + timedelta(seconds=30)),
                "remember": True,
            },
        )
    assert overridden.status_code == 200, overridden.text
    assert "Max-Age" in _cookie(overridden, "sw_session")


async def test_password_change_keeps_remember(app: FastAPI) -> None:
    await make_user(app, "ada@example.com", password=PASSWORD)
    async with client_for(app) as http:
        signed_in = await http.post(
            LOGIN, json={"email": "ada@example.com", "password": PASSWORD, "remember": True}
        )
        csrf = signed_in.json()["csrf_token"]
        changed = await http.post(
            "/api/v1/auth/password",
            json={"current_password": PASSWORD, "new_password": PASSWORD + " again"},
            headers={"X-CSRF-Token": csrf},
        )
    assert changed.status_code == 200, changed.text
    assert "Max-Age" in _cookie(changed, "sw_session")
