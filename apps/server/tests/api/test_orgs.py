import uuid

from fastapi import FastAPI
from server_support.actors import client_for, make_actor, make_user, services
from server_support.world import build_world

from stackweight_server.rbac.permissions import OrgRole, ProjectRole, SubjectType
from stackweight_server.repositories.orgs import OrgRepository, TeamRepository
from stackweight_server.repositories.projects import GrantRepository, GrantSpec, ProjectRepository


async def test_creator_becomes_owner(app: FastAPI) -> None:
    root = await make_actor(app, "root@example.com", is_superadmin=True)
    async with client_for(app, root) as http:
        created = await http.post("/api/v1/orgs", json={"name": "Acme", "slug": "acme"})
        assert created.status_code == 201, created.text
        body = created.json()
        assert "org.delete" in body["my_permissions"]
        assert body["settings"]["members_can_create_projects"] is False
        mine = (await http.get("/api/v1/orgs")).json()
        assert [(o["slug"], o["role"]) for o in mine] == [("acme", "owner")]
        dup = await http.post("/api/v1/orgs", json={"name": "Again", "slug": "acme"})
        assert dup.status_code == 409
        bad = await http.post("/api/v1/orgs", json={"name": "X", "slug": "Not A Slug"})
        assert bad.status_code == 422


async def test_org_creation_needs_superadmin_unless_self_service(app: FastAPI) -> None:
    plain = await make_actor(app)
    async with client_for(app, plain) as http:
        refused = await http.post("/api/v1/orgs", json={"name": "Mine", "slug": "mine"})
        assert refused.status_code == 403
    services(app).settings.self_service_orgs = True
    try:
        async with client_for(app, plain) as http:
            ok = await http.post("/api/v1/orgs", json={"name": "Mine", "slug": "mine"})
            assert ok.status_code == 201
    finally:
        services(app).settings.self_service_orgs = False


async def test_get_org_includes_my_permissions(app: FastAPI) -> None:
    world = await build_world(app)
    async with client_for(app, world.member) as http:
        body = (await http.get(f"/api/v1/orgs/{world.org.id}")).json()
    assert body["my_permissions"] == ["org.read"]
    async with client_for(app, world.admin) as http:
        body = (await http.get(f"/api/v1/orgs/{world.org.id}")).json()
    assert "org.members.manage" in body["my_permissions"]
    assert "org.delete" not in body["my_permissions"]


async def test_update_org_settings(app: FastAPI) -> None:
    world = await build_world(app)
    url = f"/api/v1/orgs/{world.org.id}"
    async with client_for(app, world.admin) as http:
        ok = await http.patch(
            url, json={"name": "Acme Ltd", "settings": {"members_can_create_projects": True}}
        )
        assert ok.status_code == 200, ok.text
        assert ok.json()["name"] == "Acme Ltd"
        assert ok.json()["settings"]["members_can_create_projects"] is True
        assert ok.json()["settings"]["require_mfa"] is False
        unknown = await http.patch(url, json={"settings": {"colour": "blue"}})
        assert unknown.status_code == 422
        wrong = await http.patch(url, json={"settings": {"display_currency": "euros"}})
        assert wrong.status_code == 422
    async with client_for(app, world.member) as http:
        assert (await http.patch(url, json={"name": "Nope"})).status_code == 403


async def test_last_owner_cannot_be_removed_or_demoted(app: FastAPI) -> None:
    world = await build_world(app)
    owner_url = f"/api/v1/orgs/{world.org.id}/members/{world.owner.id}"
    async with client_for(app, world.owner) as http:
        demote = await http.patch(owner_url, json={"role": "admin"})
        assert demote.status_code == 409
        assert demote.json()["code"] == "last_owner"
        assert (await http.delete(owner_url)).status_code == 409
        promote = await http.patch(
            f"/api/v1/orgs/{world.org.id}/members/{world.admin.id}", json={"role": "owner"}
        )
        assert promote.status_code == 200
        assert (await http.patch(owner_url, json={"role": "admin"})).status_code == 200


async def test_admin_cannot_grant_owner(app: FastAPI) -> None:
    world = await build_world(app)
    base = f"/api/v1/orgs/{world.org.id}"
    newcomer = await make_user(app, "new@example.com")
    async with client_for(app, world.admin) as http:
        promote = await http.patch(f"{base}/members/{world.member.id}", json={"role": "owner"})
        assert promote.status_code == 403
        add = await http.post(f"{base}/members", json={"email": newcomer.email, "role": "owner"})
        assert add.status_code == 403
        invite = await http.post(
            f"{base}/invites", json={"email": "x@example.com", "role": "owner"}
        )
        assert invite.status_code == 403
        demote_owner = await http.patch(f"{base}/members/{world.owner.id}", json={"role": "member"})
        assert demote_owner.status_code == 403
        remove_owner = await http.delete(f"{base}/members/{world.owner.id}")
        assert remove_owner.status_code == 403


async def test_add_member_rules(app: FastAPI) -> None:
    world = await build_world(app)
    newcomer = await make_user(app, "new@example.com")
    url = f"/api/v1/orgs/{world.org.id}/members"
    async with client_for(app, world.admin) as http:
        added = await http.post(url, json={"email": "NEW@example.com"})
        assert added.status_code == 201
        assert added.json()["user_id"] == str(newcomer.id)
        assert added.json()["role"] == "member"
        assert (await http.post(url, json={"email": "new@example.com"})).status_code == 409
        missing = await http.post(url, json={"email": "ghost@example.com"})
        assert missing.status_code == 422
        assert missing.json()["code"] == "no_such_user"
        listed = (await http.get(url)).json()
    assert {m["email"] for m in listed} == {
        "owner@example.com",
        "admin@example.com",
        "member@example.com",
        "new@example.com",
    }


async def test_removing_member_drops_team_and_grant_access(app: FastAPI) -> None:
    world = await build_world(app)
    async with services(app).sessionmaker() as db:
        team = await TeamRepository(db).add(world.org.id, "ops")
        await TeamRepository(db).add_member(team.id, world.member.id)
        project = await ProjectRepository(db).add(world.org.id, "Api", "api")
        await GrantRepository(db).replace(
            project.id, [GrantSpec(SubjectType.USER, world.member.id, ProjectRole.VIEWER)]
        )
        await db.commit()
    async with client_for(app, world.admin) as http:
        removed = await http.delete(f"/api/v1/orgs/{world.org.id}/members/{world.member.id}")
        assert removed.status_code == 204
        again = await http.delete(f"/api/v1/orgs/{world.org.id}/members/{world.member.id}")
        assert again.status_code == 404
    async with services(app).sessionmaker() as db:
        assert await TeamRepository(db).list_member_ids(team.id) == []
        assert await GrantRepository(db).list_for_project(project.id) == []
    async with client_for(app, world.member) as http:
        assert (await http.get(f"/api/v1/orgs/{world.org.id}")).status_code == 404


async def test_other_org_admin_gets_404(app: FastAPI) -> None:
    world = await build_world(app)
    async with client_for(app, world.other_admin) as http:
        for method, path in [
            ("GET", f"/api/v1/orgs/{world.org.id}"),
            ("PATCH", f"/api/v1/orgs/{world.org.id}"),
            ("DELETE", f"/api/v1/orgs/{world.org.id}"),
            ("GET", f"/api/v1/orgs/{world.org.id}/members"),
            ("GET", f"/api/v1/orgs/{world.org.id}/audit"),
            ("GET", f"/api/v1/orgs/{uuid.uuid4()}"),
        ]:
            response = await http.request(method, path, json={} if method == "PATCH" else None)
            assert response.status_code == 404, (method, path, response.text)


async def test_delete_org(app: FastAPI) -> None:
    world = await build_world(app)
    async with client_for(app, world.admin) as http:
        assert (await http.delete(f"/api/v1/orgs/{world.org.id}")).status_code == 403
    async with client_for(app, world.owner) as http:
        assert (await http.delete(f"/api/v1/orgs/{world.org.id}")).status_code == 204
        assert (await http.get(f"/api/v1/orgs/{world.org.id}")).status_code == 404
    async with services(app).sessionmaker() as db:
        assert await OrgRepository(db).get(world.org.id) is None
        assert (
            await OrgRepository(db).get_member(world.other_org.id, world.other_admin.id)
        ).role is OrgRole.OWNER  # type: ignore[union-attr]


async def test_org_requiring_mfa_blocks_member_without_totp(app: FastAPI) -> None:
    world = await build_world(app, {"require_mfa": True})
    async with client_for(app, world.member) as http:
        blocked = await http.get(f"/api/v1/orgs/{world.org.id}")
        assert blocked.status_code == 403
        assert blocked.json()["code"] == "mfa_enrolment_required"
