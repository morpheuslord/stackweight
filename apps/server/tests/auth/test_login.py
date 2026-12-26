from datetime import UTC, datetime

from fastapi import FastAPI
from httpx import AsyncClient
from server_support.actors import client_for, make_actor, make_user

from stackweight_server.auth.passwords import PasswordService
from stackweight_server.db.models import User

PASSWORD = "correct horse battery staple"


async def test_password_service_round_trip() -> None:
    service = PasswordService()
    stored = service.hash("s3cret-value-long")
    assert stored.startswith("$argon2id$")
    assert service.verify(stored, "s3cret-value-long")
    assert not service.verify(stored, "wrong")
    assert not service.verify("not-a-hash", "s3cret-value-long")
    assert not service.needs_rehash(stored)
    weaker = PasswordService(time_cost=1, memory_cost=8192, parallelism=1).hash("x")
    assert service.needs_rehash(weaker)


async def test_login_sets_httponly_secure_lax_cookie(app: FastAPI, client: AsyncClient) -> None:
    user = await make_user(app, "ada@example.com", password=PASSWORD)
    response = await client.post(
        "/api/v1/auth/login", json={"email": "ADA@example.com", "password": PASSWORD}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["user"]["id"] == str(user.id)
    assert body["user"]["email"] == "ada@example.com"
    assert body["csrf_token"]
    cookies = response.headers.get_list("set-cookie")
    session = next(c for c in cookies if c.startswith("sw_session="))
    lowered = session.lower()
    assert "httponly" in lowered and "secure" in lowered and "samesite=lax" in lowered
    assert "path=/" in lowered
    csrf = next(c for c in cookies if c.startswith("sw_csrf="))
    assert "httponly" not in csrf.lower() and "secure" in csrf.lower()
    assert f"sw_csrf={body['csrf_token']}" in csrf
    me = await client.get("/api/v1/auth/me")
    assert me.status_code == 200
    assert me.json()["email"] == "ada@example.com"


async def test_wrong_password_generic_401(app: FastAPI, client: AsyncClient) -> None:
    await make_user(app, "ada@example.com", password=PASSWORD)
    wrong = await client.post(
        "/api/v1/auth/login", json={"email": "ada@example.com", "password": "nope-nope-nope"}
    )
    unknown = await client.post(
        "/api/v1/auth/login", json={"email": "nobody@example.com", "password": "nope-nope-nope"}
    )
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json()["detail"] == unknown.json()["detail"]
    assert "set-cookie" not in wrong.headers


async def test_disabled_user_cannot_log_in(app: FastAPI, client: AsyncClient) -> None:
    user = await make_user(app, "ada@example.com", password=PASSWORD)
    async with app.state.services.sessionmaker() as db:
        row = await db.get(User, user.id)
        row.disabled_at = datetime.now(UTC)
        await db.commit()
    response = await client.post(
        "/api/v1/auth/login", json={"email": "ada@example.com", "password": PASSWORD}
    )
    assert response.status_code == 401


async def test_login_rate_limited_after_10_in_15_minutes(app: FastAPI, client: AsyncClient) -> None:
    await make_user(app, "ada@example.com", password=PASSWORD)
    body = {"email": "ada@example.com", "password": "wrong-password-x"}
    for _ in range(10):
        assert (await client.post("/api/v1/auth/login", json=body)).status_code == 401
    limited = await client.post(
        "/api/v1/auth/login", json={"email": "ada@example.com", "password": PASSWORD}
    )
    assert limited.status_code == 429
    assert int(limited.headers["retry-after"]) > 0
    assert limited.json()["detail"] == "Too many attempts. Try again in 15 minutes."
    other = await client.post(
        "/api/v1/auth/login", json={"email": "other@example.com", "password": "x" * 12}
    )
    assert other.status_code == 401


async def test_login_body_rejects_extra_fields(client: AsyncClient) -> None:
    response = await client.post(
        "/api/v1/auth/login",
        json={"email": "a@example.com", "password": "x" * 12, "stay": True},
    )
    assert response.status_code == 422


async def test_logout_revokes_session(app: FastAPI) -> None:
    actor = await make_actor(app)
    async with client_for(app, actor) as http:
        assert (await http.get("/api/v1/auth/me")).status_code == 200
        out = await http.post("/api/v1/auth/logout")
        assert out.status_code == 204
        cleared = out.headers.get_list("set-cookie")
        assert any(c.startswith("sw_session=") and "Max-Age=0" in c for c in cleared)
    async with client_for(app, actor) as http:
        assert (await http.get("/api/v1/auth/me")).status_code == 401


async def test_me_requires_session(client: AsyncClient) -> None:
    response = await client.get("/api/v1/auth/me")
    assert response.status_code == 401
    assert response.headers["content-type"] == "application/problem+json"
    client.cookies.set("sw_session", "forged")
    bogus = await client.get("/api/v1/auth/me")
    assert bogus.status_code == 401
    client.cookies.set("sw_session", "x" * 200)
    assert (await client.get("/api/v1/auth/me")).status_code == 401


async def test_disabled_user_session_rejected(app: FastAPI) -> None:
    actor = await make_actor(app)
    async with app.state.services.sessionmaker() as db:
        row = await db.get(User, actor.id)
        row.disabled_at = datetime.now(UTC)
        await db.commit()
    async with client_for(app, actor) as http:
        assert (await http.get("/api/v1/auth/me")).status_code == 401


async def test_rehash_on_login_with_old_parameters(app: FastAPI, client: AsyncClient) -> None:
    from stackweight_server.auth.passwords import PasswordService

    weak = PasswordService(time_cost=1, memory_cost=8192, parallelism=1).hash(PASSWORD)
    user = await make_user(app, "old@example.com")
    async with app.state.services.sessionmaker() as db:
        row = await db.get(User, user.id)
        row.password_hash = weak
        await db.commit()
    response = await client.post(
        "/api/v1/auth/login", json={"email": "old@example.com", "password": PASSWORD}
    )
    assert response.status_code == 200
    async with app.state.services.sessionmaker() as db:
        row = await db.get(User, user.id)
        assert row.password_hash != weak
        assert not app.state.services.passwords.needs_rehash(row.password_hash)


async def test_bearer_without_agent_key_is_401(client: AsyncClient) -> None:
    response = await client.get("/api/v1/auth/me", headers={"Authorization": "Basic abc"})
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
