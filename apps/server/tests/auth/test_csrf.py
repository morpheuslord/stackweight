from datetime import UTC, datetime, timedelta

from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from server_support.actors import BASE_URL, client_for, make_actor, services

from stackweight_server.auth.agent_keys import AgentKeyService
from stackweight_server.repositories.orgs import OrgRepository
from stackweight_server.repositories.projects import ProjectRepository


async def test_unsafe_method_without_csrf_403(app: FastAPI) -> None:
    actor = await make_actor(app)
    cookies = {"sw_session": actor.token, "sw_csrf": actor.csrf}
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url=BASE_URL, cookies=cookies
    ) as http:
        missing = await http.post("/api/v1/auth/logout")
        assert missing.status_code == 403
        wrong = await http.post("/api/v1/auth/logout", headers={"X-CSRF-Token": "x" * 43})
        assert wrong.status_code == 403
        # The header must match the token of this session, not only the cookie.
        http.cookies.set("sw_csrf", "y" * 43)
        forged = await http.post("/api/v1/auth/logout", headers={"X-CSRF-Token": "y" * 43})
        assert forged.status_code == 403
        # Safe methods need no token.
        assert (await http.get("/api/v1/auth/me")).status_code == 200
    async with client_for(app, actor) as http:
        assert (await http.post("/api/v1/auth/logout")).status_code == 204


async def test_agent_key_cannot_use_user_endpoints(app: FastAPI) -> None:
    svc = services(app)
    async with svc.sessionmaker() as db:
        org = await OrgRepository(db).add("Acme", "acme")
        project = await ProjectRepository(db).add(org.id, "Api", "api")
        token, key = await AgentKeyService(db).generate(project, "ci", created_by=None)
        await db.commit()
    headers = {"Authorization": f"Bearer {token}"}
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url=BASE_URL, headers=headers
    ) as http:
        me = await http.get("/api/v1/auth/me")
        assert me.status_code == 403
        out = await http.post("/api/v1/auth/logout")
        assert out.status_code == 403
        assert token not in me.text
    async with AsyncClient(
        transport=ASGITransport(app=app),
        base_url=BASE_URL,
        headers={"Authorization": "Bearer swk_nope_AAAAAAAAAAAA"},
    ) as http:
        assert (await http.get("/api/v1/auth/me")).status_code == 401
    assert key.expires_at > datetime.now(UTC) + timedelta(days=89)
