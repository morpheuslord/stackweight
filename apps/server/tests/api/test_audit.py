from datetime import UTC, datetime

from fastapi import FastAPI
from server_support.actors import client_for, make_actor, services
from server_support.world import build_world

from stackweight_server.audit.service import AuditService
from stackweight_server.db.models import AuditEvent
from stackweight_server.db.models.enums import ActorType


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


async def test_audit_names_actors_and_filters_by_family_and_target(app: FastAPI) -> None:
    world = await build_world(app)
    async with client_for(app, world.owner) as http:
        team = (await http.post(f"/api/v1/orgs/{world.org.id}/teams", json={"name": "a"})).json()
        await http.patch(f"/api/v1/teams/{team['id']}", json={"name": "b"})
        await http.patch(f"/api/v1/orgs/{world.org.id}", json={"name": "Acme 2"})
        url = f"/api/v1/orgs/{world.org.id}/audit"
        teams = (await http.get(url, params={"action_prefix": "team."})).json()
        target = (await http.get(url, params={"target_id": team["id"]})).json()
        kind = (await http.get(url, params={"target_type": "organisation"})).json()
        everything = (await http.get(url)).json()
        later = (await http.get(url, params={"after": everything[0]["at"]})).json()
        actions = (await http.get(f"{url}/actions")).json()
    assert [e["action"] for e in teams] == ["team.updated", "team.created"]
    assert teams[0]["actor_email"] == "owner@example.com"
    assert {e["target_id"] for e in target} == {team["id"]}
    assert [e["action"] for e in kind] == ["org.updated"]
    assert [e["action"] for e in later] == ["org.updated"]
    assert actions == sorted({e["action"] for e in everything})
    async with client_for(app, world.member) as http:
        assert (await http.get(f"{url}/actions")).status_code == 403


async def test_audit_pages_through_events_of_one_instant(app: FastAPI) -> None:
    world = await build_world(app)
    instant = datetime(2026, 12, 1, tzinfo=UTC)
    async with services(app).sessionmaker() as db:
        db.add_all(
            AuditEvent(
                org_id=world.org.id,
                actor_type=ActorType.SYSTEM,
                action="test.event",
                target_type="org",
                data={"n": n},
                at=instant,
            )
            for n in range(7)
        )
        await db.commit()
    url = f"/api/v1/orgs/{world.org.id}/audit"
    seen: list[int] = []
    params: dict[str, str] = {"action": "test.event", "limit": "3"}
    async with client_for(app, world.owner) as http:
        while True:
            page = (await http.get(url, params=params)).json()
            if not page:
                break
            seen.extend(e["data"]["n"] for e in page)
            params.update(before=page[-1]["at"], before_id=page[-1]["id"])
    assert sorted(seen) == list(range(7)) and len(seen) == 7


async def test_instance_audit_log(app: FastAPI) -> None:
    world = await build_world(app)
    root = await make_actor(app, "root@example.com", is_superadmin=True)
    async with client_for(app, root) as http:
        await http.patch(f"/api/v1/admin/users/{world.stranger.id}", json={"disabled": True})
        events = await http.get("/api/v1/admin/audit")
        filtered = await http.get("/api/v1/admin/audit", params={"action_prefix": "instance.user"})
    assert events.status_code == 200, events.text
    assert [e["action"] for e in events.json()] == ["instance.user.disabled"]
    assert events.json()[0]["actor_email"] == "root@example.com"
    assert len(filtered.json()) == 1
    async with services(app).sessionmaker() as db:
        told = ("user.password_changed", "password_reset.requested", "instance.mail.tested")
        for action in told:
            await AuditService(db).record(None, action, "user", world.member.id, org_id=None)
        await db.commit()
    async with client_for(app, root) as http:
        families = {"action_prefix": "user.,password_reset.,device."}
        signs = await http.get("/api/v1/admin/audit", params=families)
        first = (await http.get("/api/v1/admin/audit", params={"limit": 1})).json()
        after = await http.get("/api/v1/admin/audit", params={"before_id": first[0]["id"]})
    assert {e["action"] for e in signs.json()} == set(told[:2])
    assert first[0]["id"] not in {e["id"] for e in after.json()}
    assert len(after.json()) == 3
    async with client_for(app, world.owner) as http:
        assert (await http.get("/api/v1/admin/audit")).status_code == 403
