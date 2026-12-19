from fastapi import FastAPI
from server_support.actors import client_for
from server_support.world import build_world


async def test_audit_filter_by_actor_and_action(app: FastAPI) -> None:
    world = await build_world(app)
    async with client_for(app, world.admin) as http:
        await http.post(f"/api/v1/orgs/{world.org.id}/teams", json={"name": "a"})
    async with client_for(app, world.owner) as http:
        await http.post(f"/api/v1/orgs/{world.org.id}/teams", json={"name": "b"})
        await http.patch(f"/api/v1/orgs/{world.org.id}", json={"name": "Acme 2"})
        url = f"/api/v1/orgs/{world.org.id}/audit"
        everything = (await http.get(url)).json()
        assert [e["action"] for e in everything] == ["org.updated", "team.created", "team.created"]
        by_admin = (await http.get(url, params={"actor_id": str(world.admin.id)})).json()
        assert [e["data"]["name"] for e in by_admin] == ["a"]
        renames = (await http.get(url, params={"action": "org.updated"})).json()
        assert renames[0]["data"] == {"changed": ["name"]}
        assert renames[0]["actor_type"] == "user"
        limited = (await http.get(url, params={"limit": 1})).json()
        assert len(limited) == 1
        older = (await http.get(url, params={"before": everything[0]["at"]})).json()
        assert "org.updated" not in [e["action"] for e in older]
        assert (await http.get(url, params={"limit": 0})).status_code == 422
