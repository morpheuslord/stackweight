from fastapi import FastAPI
from server_support.actors import client_for, make_actor, services
from server_support.world import build_project_world


async def test_json_body_over_limit_413(app: FastAPI) -> None:
    services(app).settings.max_request_body_bytes = 2048
    world = await build_project_world(app)
    big = {"name": "x" * 4000}
    async with client_for(app, world.owner) as http:
        declared = await http.post(f"/api/v1/orgs/{world.org.id}/projects", json=big)

        async def chunks():  # type: ignore[no-untyped-def]
            yield b'{"name": "'
            yield b"x" * 4000
            yield b'", "slug": "a"}'

        streamed = await http.post(
            f"/api/v1/orgs/{world.org.id}/projects",
            content=chunks(),
            headers={"Content-Type": "application/json"},
        )
        small = await http.post(
            f"/api/v1/orgs/{world.org.id}/projects", json={"name": "Web", "slug": "web"}
        )
    assert declared.status_code == 413
    assert declared.json()["limit_bytes"] == 2048
    assert streamed.status_code == 413, streamed.text
    assert small.status_code == 201


async def test_streamed_endpoints_keep_their_own_limits(app: FastAPI) -> None:
    services(app).settings.max_request_body_bytes = 1024
    admin = await make_actor(app, "root@example.com", is_superadmin=True)
    async with client_for(app, admin) as http:
        response = await http.post("/api/v1/pricing/import", content=b"\x1f\x8b" + b"x" * 5000)
    assert response.status_code == 202
