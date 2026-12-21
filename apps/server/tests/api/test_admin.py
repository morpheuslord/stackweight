import uuid

from fastapi import FastAPI
from server_support.actors import client_for, make_actor, services
from sqlalchemy import select

from stackweight_server.db.models import AuditEvent, User


async def _actions(app: FastAPI) -> list[str]:
    async with services(app).sessionmaker() as db:
        return list((await db.execute(select(AuditEvent.action))).scalars().all())


async def test_non_superadmin_gets_403_on_every_admin_route(app: FastAPI) -> None:
    user = await make_actor(app, "someone@example.com")
    async with client_for(app, user) as http:
        assert (await http.get("/api/v1/admin/users")).status_code == 403
        assert (await http.get("/api/v1/admin/orgs")).status_code == 403
        patched = await http.patch(f"/api/v1/admin/users/{user.id}", json={"is_superadmin": True})
    assert patched.status_code == 403
    async with services(app).sessionmaker() as db:
        row = await db.get(User, user.id)
    assert row is not None and row.is_superadmin is False


async def test_list_users_with_their_organisations(app: FastAPI) -> None:
    admin = await make_actor(app, "root@example.com", is_superadmin=True)
    member = await make_actor(app, "mira@example.com")
    async with client_for(app, admin) as http:
        org = (await http.post("/api/v1/orgs", json={"name": "Atlas", "slug": "atlas"})).json()
        added = await http.post(
            f"/api/v1/orgs/{org['id']}/members", json={"email": member.user.email}
        )
        assert added.status_code == 201, added.text
        response = await http.get("/api/v1/admin/users")
    assert response.status_code == 200, response.text
    by_email = {u["email"]: u for u in response.json()}
    assert by_email["mira@example.com"]["orgs"] == ["atlas"]
    assert by_email["mira@example.com"]["disabled"] is False
    assert by_email["root@example.com"]["is_superadmin"] is True
    assert by_email["root@example.com"]["orgs"] == ["atlas"]


async def test_list_orgs_with_counts(app: FastAPI) -> None:
    admin = await make_actor(app, "root@example.com", is_superadmin=True)
    async with client_for(app, admin) as http:
        org = (await http.post("/api/v1/orgs", json={"name": "Atlas", "slug": "atlas"})).json()
        made = await http.post(
            f"/api/v1/orgs/{org['id']}/projects", json={"name": "Shop", "slug": "shop"}
        )
        assert made.status_code == 201, made.text
        await http.post("/api/v1/orgs", json={"name": "Empty", "slug": "empty"})
        response = await http.get("/api/v1/admin/orgs")
    assert response.status_code == 200, response.text
    rows = {o["slug"]: o for o in response.json()}
    assert rows["atlas"]["member_count"] == 1 and rows["atlas"]["project_count"] == 1
    assert rows["empty"]["project_count"] == 0


async def test_disable_ends_sessions_and_enable_restores(app: FastAPI) -> None:
    admin = await make_actor(app, "root@example.com", is_superadmin=True)
    target = await make_actor(app, "tomas@example.com")
    async with client_for(app, admin) as http:
        response = await http.patch(f"/api/v1/admin/users/{target.id}", json={"disabled": True})
    assert response.status_code == 200, response.text
    assert response.json()["disabled"] is True
    assert response.json()["disabled_at"] is not None
    async with client_for(app, target) as http:
        assert (await http.get("/api/v1/auth/me")).status_code == 401
    assert await services(app).sessions.get(target.token) is None
    async with client_for(app, admin) as http:
        enabled = await http.patch(f"/api/v1/admin/users/{target.id}", json={"disabled": False})
    assert enabled.json()["disabled"] is False
    actions = await _actions(app)
    assert "instance.user.disabled" in actions and "instance.user.enabled" in actions


async def test_grant_and_revoke_superadmin(app: FastAPI) -> None:
    admin = await make_actor(app, "root@example.com", is_superadmin=True)
    other = await make_actor(app, "second@example.com")
    async with client_for(app, admin) as http:
        granted = await http.patch(f"/api/v1/admin/users/{other.id}", json={"is_superadmin": True})
        assert granted.status_code == 200 and granted.json()["is_superadmin"] is True
        revoked = await http.patch(f"/api/v1/admin/users/{admin.id}", json={"is_superadmin": False})
    assert revoked.status_code == 200, revoked.text
    assert revoked.json()["is_superadmin"] is False
    actions = await _actions(app)
    assert "instance.user.superadmin_granted" in actions
    assert "instance.user.superadmin_revoked" in actions


async def test_refuses_to_remove_the_last_superadmin(app: FastAPI) -> None:
    admin = await make_actor(app, "root@example.com", is_superadmin=True)
    disabled_admin = await make_actor(app, "old-root@example.com", is_superadmin=True)
    async with client_for(app, admin) as http:
        off = await http.patch(f"/api/v1/admin/users/{disabled_admin.id}", json={"disabled": True})
        assert off.status_code == 200, off.text
        demote = await http.patch(f"/api/v1/admin/users/{admin.id}", json={"is_superadmin": False})
        disable_self = await http.patch(f"/api/v1/admin/users/{admin.id}", json={"disabled": True})
    assert demote.status_code == 409
    assert demote.json()["code"] == "last_superadmin"
    assert disable_self.status_code == 409
    assert disable_self.json()["code"] == "cannot_disable_self"
    async with services(app).sessionmaker() as db:
        row = await db.get(User, admin.id)
    assert row is not None and row.is_superadmin is True and row.disabled_at is None


async def test_unknown_user_is_404(app: FastAPI) -> None:
    admin = await make_actor(app, "root@example.com", is_superadmin=True)
    async with client_for(app, admin) as http:
        response = await http.patch(f"/api/v1/admin/users/{uuid.uuid4()}", json={"disabled": True})
        extra = await http.patch(f"/api/v1/admin/users/{admin.id}", json={"role": "x"})
    assert response.status_code == 404
    assert extra.status_code == 422
