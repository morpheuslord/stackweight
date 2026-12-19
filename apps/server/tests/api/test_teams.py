import uuid

from fastapi import FastAPI
from server_support.actors import client_for, services
from server_support.world import build_world

from stackweight_server.rbac.permissions import ProjectRole, SubjectType
from stackweight_server.repositories.projects import GrantRepository, GrantSpec, ProjectRepository


async def test_team_life_cycle(app: FastAPI) -> None:
    world = await build_world(app)
    base = f"/api/v1/orgs/{world.org.id}/teams"
    async with client_for(app, world.admin) as http:
        created = await http.post(base, json={"name": "ops"})
        assert created.status_code == 201
        team = created.json()
        assert (await http.post(base, json={"name": "ops"})).status_code == 409
        url = f"/api/v1/teams/{team['id']}"
        added = await http.put(f"{url}/members/{world.member.id}")
        assert added.status_code == 200
        assert added.json()["member_ids"] == [str(world.member.id)]
        repeat = await http.put(f"{url}/members/{world.member.id}")
        assert repeat.json()["member_ids"] == [str(world.member.id)]
        outsider = await http.put(f"{url}/members/{world.other_admin.id}")
        assert outsider.status_code == 422
        renamed = await http.patch(url, json={"name": "platform"})
        assert renamed.json()["name"] == "platform"
        assert renamed.json()["member_ids"] == [str(world.member.id)]
    async with client_for(app, world.member) as http:
        listed = (await http.get(base)).json()
        assert [(t["name"], t["member_ids"]) for t in listed] == [
            ("platform", [str(world.member.id)])
        ]
        assert (await http.post(base, json={"name": "mine"})).status_code == 403
    async with client_for(app, world.admin) as http:
        removed = await http.delete(f"{url}/members/{world.member.id}")
        assert removed.status_code == 204
        assert (await http.delete(f"{url}/members/{world.member.id}")).status_code == 404
        assert (await http.delete(url)).status_code == 204
        assert (await http.delete(url)).status_code == 404


async def test_rename_to_taken_name_conflicts(app: FastAPI) -> None:
    world = await build_world(app)
    base = f"/api/v1/orgs/{world.org.id}/teams"
    async with client_for(app, world.admin) as http:
        await http.post(base, json={"name": "a"})
        b = (await http.post(base, json={"name": "b"})).json()
        clash = await http.patch(f"/api/v1/teams/{b['id']}", json={"name": "a"})
        assert clash.status_code == 409


async def test_deleting_team_removes_its_grants(app: FastAPI) -> None:
    world = await build_world(app)
    async with client_for(app, world.admin) as http:
        team = (await http.post(f"/api/v1/orgs/{world.org.id}/teams", json={"name": "ops"})).json()
    team_id = uuid.UUID(team["id"])
    async with services(app).sessionmaker() as db:
        project = await ProjectRepository(db).add(world.org.id, "Api", "api")
        await GrantRepository(db).replace(
            project.id, [GrantSpec(SubjectType.TEAM, team_id, ProjectRole.EDITOR)]
        )
        await db.commit()
    async with client_for(app, world.admin) as http:
        assert (await http.delete(f"/api/v1/teams/{team_id}")).status_code == 204
    async with services(app).sessionmaker() as db:
        assert await GrantRepository(db).list_for_project(project.id) == []


async def test_team_in_other_org_is_404(app: FastAPI) -> None:
    world = await build_world(app)
    async with client_for(app, world.admin) as http:
        team = (await http.post(f"/api/v1/orgs/{world.org.id}/teams", json={"name": "ops"})).json()
    async with client_for(app, world.other_admin) as http:
        url = f"/api/v1/teams/{team['id']}"
        assert (await http.patch(url, json={"name": "x"})).status_code == 404
        assert (await http.delete(url)).status_code == 404
        assert (await http.put(f"{url}/members/{world.other_admin.id}")).status_code == 404
