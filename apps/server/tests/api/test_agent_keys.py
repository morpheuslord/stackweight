from datetime import UTC, datetime, timedelta

import time_machine
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from server_support.actors import BASE_URL, client_for
from server_support.world import ProjectWorld, build_project_world


def _bearer(app: FastAPI, token: str) -> AsyncClient:
    return AsyncClient(
        transport=ASGITransport(app=app),
        base_url=BASE_URL,
        headers={"Authorization": f"Bearer {token}"},
    )


async def _create(app: FastAPI, world: ProjectWorld, **body: object) -> dict:  # type: ignore[type-arg]
    async with client_for(app, world.maintainer) as http:
        response = await http.post(
            f"/api/v1/projects/{world.project.id}/agent-keys",  # type: ignore[union-attr]
            json={"name": "ci", **body},
        )
    assert response.status_code == 201, response.text
    created: dict = response.json()  # type: ignore[type-arg]
    return created


async def test_key_plaintext_returned_once(app: FastAPI) -> None:
    world = await build_project_world(app)
    created = await _create(app, world)
    token = created["token"]
    short = world.project.id.hex[-8:]  # type: ignore[union-attr]
    assert token.startswith(f"swk_{short}_") and len(token) == len(f"swk_{short}_") + 52
    assert created["key"]["prefix"] == token[: len(f"swk_{short}_") + 8]
    async with client_for(app, world.maintainer) as http:
        listed = await http.get(f"/api/v1/projects/{world.project.id}/agent-keys")  # type: ignore[union-attr]
    assert token not in listed.text
    assert token[len(created["key"]["prefix"]) :] not in listed.text


async def test_key_list_never_contains_plaintext(app: FastAPI) -> None:
    world = await build_project_world(app)
    tokens = [(await _create(app, world, name=f"k{i}"))["token"] for i in range(3)]
    async with client_for(app, world.maintainer) as http:
        listed = await http.get(f"/api/v1/projects/{world.project.id}/agent-keys")  # type: ignore[union-attr]
    body = listed.json()
    assert len(body) == 3
    assert all(set(k) >= {"prefix", "expires_at"} and "key_hash" not in k for k in body)
    for token in tokens:
        assert token not in listed.text


async def test_agent_key_whoami(app: FastAPI) -> None:
    world = await build_project_world(app)
    created = await _create(app, world, expires_in_days=30)
    async with _bearer(app, created["token"]) as http:
        response = await http.get("/api/v1/agent/whoami")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["project_id"] == str(world.project.id)  # type: ignore[union-attr]
    assert body["project_name"] == "Api"
    assert body["key_name"] == "ci"
    assert body["expires_at"] == created["key"]["expires_at"]
    async with client_for(app, world.maintainer) as http:
        listed = (await http.get(f"/api/v1/projects/{world.project.id}/agent-keys")).json()  # type: ignore[union-attr]
        assert listed[0]["last_used_at"] is not None
        assert listed[0]["last_used_ip"] == "127.0.0.1"
        assert (await http.get("/api/v1/agent/whoami")).status_code == 403


async def test_expired_key_401(app: FastAPI) -> None:
    world = await build_project_world(app)
    created = await _create(app, world, expires_in_days=1)
    with time_machine.travel(datetime.now(UTC) + timedelta(days=1, minutes=1)):
        async with _bearer(app, created["token"]) as http:
            assert (await http.get("/api/v1/agent/whoami")).status_code == 401


async def test_revoked_key_401(app: FastAPI) -> None:
    world = await build_project_world(app)
    created = await _create(app, world)
    url = f"/api/v1/projects/{world.project.id}/agent-keys/{created['key']['id']}"  # type: ignore[union-attr]
    async with client_for(app, world.maintainer) as http:
        assert (await http.delete(url)).status_code == 204
        listed = (await http.get(url.rsplit("/", 1)[0])).json()
        assert listed[0]["revoked_at"] is not None
    async with _bearer(app, created["token"]) as http:
        assert (await http.get("/api/v1/agent/whoami")).status_code == 401
    async with _bearer(app, created["token"][:-1] + "A") as http:
        assert (await http.get("/api/v1/agent/whoami")).status_code == 401


async def test_expiry_over_365_rejected(app: FastAPI) -> None:
    world = await build_project_world(app)
    async with client_for(app, world.maintainer) as http:
        url = f"/api/v1/projects/{world.project.id}/agent-keys"  # type: ignore[union-attr]
        too_long = await http.post(url, json={"name": "ci", "expires_in_days": 366})
        assert too_long.status_code == 422
        ok = await http.post(url, json={"name": "ci", "expires_in_days": 365})
        assert ok.status_code == 201


async def test_agent_key_cannot_manage_projects(app: FastAPI) -> None:
    world = await build_project_world(app)
    created = await _create(app, world)
    async with _bearer(app, created["token"]) as http:
        pid = world.project.id  # type: ignore[union-attr]
        assert (await http.get(f"/api/v1/projects/{pid}")).status_code == 403
        assert (await http.get(f"/api/v1/projects/{pid}/agent-keys")).status_code == 403
        assert (await http.get(f"/api/v1/orgs/{world.org.id}")).status_code == 404


async def test_editor_cannot_manage_keys(app: FastAPI) -> None:
    world = await build_project_world(app)
    async with client_for(app, world.editor) as http:
        url = f"/api/v1/projects/{world.project.id}/agent-keys"  # type: ignore[union-attr]
        assert (await http.get(url)).status_code == 403
        assert (await http.post(url, json={"name": "x"})).status_code == 403
