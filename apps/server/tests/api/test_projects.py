import uuid

from fastapi import FastAPI
from server_support.actors import Actor, client_for, make_actor, services
from server_support.world import build_project_world, build_world
from sqlalchemy import event

from stackweight_server.rbac.permissions import OrgRole
from stackweight_server.repositories.orgs import OrgRepository


async def test_create_and_list_projects(app: FastAPI) -> None:
    world = await build_world(app)
    base = f"/api/v1/orgs/{world.org.id}/projects"
    async with client_for(app, world.admin) as http:
        created = await http.post(base, json={"name": "Billing", "slug": "billing"})
        assert created.status_code == 201, created.text
        body = created.json()
        assert body["settings"]["retain_uploads"] is False
        assert "agentkey.manage" in body["my_permissions"]
        assert [p["slug"] for p in (await http.get(base)).json()] == ["billing"]
    async with client_for(app, world.member) as http:
        assert (await http.get(base)).json() == []
        refused = await http.post(base, json={"name": "Mine", "slug": "mine"})
        assert refused.status_code == 403


async def test_member_creates_project_when_setting_on(app: FastAPI) -> None:
    world = await build_world(app, {"members_can_create_projects": True})
    base = f"/api/v1/orgs/{world.org.id}/projects"
    async with client_for(app, world.member) as http:
        created = await http.post(base, json={"name": "Mine", "slug": "mine"})
        assert created.status_code == 201
        assert "project.access.manage" in created.json()["my_permissions"]
        assert [p["slug"] for p in (await http.get(base)).json()] == ["mine"]


async def test_project_slug_unique_per_org(app: FastAPI) -> None:
    world = await build_world(app)
    async with client_for(app, world.admin) as http:
        url = f"/api/v1/orgs/{world.org.id}/projects"
        assert (await http.post(url, json={"name": "A", "slug": "api"})).status_code == 201
        assert (await http.post(url, json={"name": "B", "slug": "api"})).status_code == 409
    async with client_for(app, world.other_admin) as http:
        url = f"/api/v1/orgs/{world.other_org.id}/projects"
        assert (await http.post(url, json={"name": "A", "slug": "api"})).status_code == 201


async def test_get_project_permissions_by_role(app: FastAPI) -> None:
    world = await build_project_world(app)
    url = f"/api/v1/projects/{world.project.id}"  # type: ignore[union-attr]
    async with client_for(app, world.viewer) as http:
        assert (await http.get(url)).json()["my_permissions"] == ["project.read", "scan.read"]
    async with client_for(app, world.member) as http:
        assert (await http.get(url)).status_code == 404


async def test_update_project_settings(app: FastAPI) -> None:
    world = await build_project_world(app)
    url = f"/api/v1/projects/{world.project.id}"  # type: ignore[union-attr]
    async with client_for(app, world.maintainer) as http:
        ok = await http.patch(
            url,
            json={
                "settings": {
                    "retain_uploads": True,
                    "discounts": {"aws": "12.5"},
                    "commitments": [
                        {
                            "provider": "aws",
                            "kind": "savings_plan",
                            "coverage_percent": 60,
                            "term_years": 1,
                        }
                    ],
                }
            },
        )
        assert ok.status_code == 200, ok.text
        settings = ok.json()["settings"]
        assert settings["retain_uploads"] is True
        assert settings["discounts"] == {"aws": "12.5"}
        assert settings["apply_free_allowances"] is True
        off = await http.patch(url, json={"settings": {"apply_free_allowances": False}})
        assert off.json()["settings"]["apply_free_allowances"] is False
        bad = await http.patch(url, json={"settings": {"discounts": {"aws": 120}}})
        assert bad.status_code == 422
        unknown = await http.patch(url, json={"settings": {"colour": "red"}})
        assert unknown.status_code == 422
        cleared = await http.patch(url, json={"settings": {"discounts": {}}})
        assert cleared.json()["settings"]["discounts"] == {}
        assert len(cleared.json()["settings"]["commitments"]) == 1
    async with client_for(app, world.editor) as http:
        assert (await http.patch(url, json={"name": "x"})).status_code == 403
        refused = await http.patch(url, json={"settings": {"retain_uploads": False}})
        assert refused.status_code == 403


async def test_maintainer_can_manage_grants_editor_cannot(app: FastAPI) -> None:
    world = await build_project_world(app)
    url = f"/api/v1/projects/{world.project.id}/grants"  # type: ignore[union-attr]
    newcomer = world.member
    async with client_for(app, world.editor) as http:
        current = (await http.get(url)).json()
        assert len(current) == 3
        payload = [{k: g[k] for k in ("subject_type", "subject_id", "role")} for g in current] + [
            {"subject_type": "user", "subject_id": str(newcomer.id), "role": "viewer"}
        ]
        assert (await http.put(url, json=payload)).status_code == 403
    async with client_for(app, world.maintainer) as http:
        replaced = await http.put(url, json=payload)
        assert replaced.status_code == 200, replaced.text
        assert len(replaced.json()) == 4
    async with client_for(app, newcomer) as http:
        assert (await http.get(f"/api/v1/projects/{world.project.id}")).status_code == 200  # type: ignore[union-attr]


async def test_grants_replace_is_idempotent(app: FastAPI) -> None:
    world = await build_project_world(app)
    url = f"/api/v1/projects/{world.project.id}/grants"  # type: ignore[union-attr]
    async with client_for(app, world.maintainer) as http:
        current = (await http.get(url)).json()
        payload = [{k: g[k] for k in ("subject_type", "subject_id", "role")} for g in current]
        first = (await http.put(url, json=payload)).json()
        second = (await http.put(url, json=payload)).json()
        assert first == second == current
        audit = (
            await http.get(
                f"/api/v1/orgs/{world.org.id}/audit", params={"action": "project.grants.replaced"}
            )
        ).status_code
    assert audit == 403  # a maintainer is a member: can see the organisation, not its log
    async with client_for(app, world.admin) as http:
        events = (
            await http.get(
                f"/api/v1/orgs/{world.org.id}/audit", params={"action": "project.grants.replaced"}
            )
        ).json()
    assert events == []


async def test_grant_subjects_validated(app: FastAPI) -> None:
    world = await build_project_world(app)
    url = f"/api/v1/projects/{world.project.id}/grants"  # type: ignore[union-attr]
    outsider = await make_actor(app)
    async with client_for(app, world.admin) as http:
        stranger = await http.put(
            url, json=[{"subject_type": "user", "subject_id": str(outsider.id), "role": "viewer"}]
        )
        assert stranger.status_code == 422
        assert stranger.json()["code"] == "unknown_subject"
        team = await http.put(
            url, json=[{"subject_type": "team", "subject_id": str(uuid.uuid4()), "role": "viewer"}]
        )
        assert team.status_code == 422
        twice = {"subject_type": "user", "subject_id": str(world.member.id), "role": "viewer"}
        dup = await http.put(url, json=[twice, {**twice, "role": "editor"}])
        assert dup.json()["code"] == "duplicate_subject"


async def test_delete_grant_and_project(app: FastAPI) -> None:
    world = await build_project_world(app)
    pid = world.project.id  # type: ignore[union-attr]
    async with client_for(app, world.maintainer) as http:
        grants = (await http.get(f"/api/v1/projects/{pid}/grants")).json()
        viewer_grant = next(g for g in grants if g["subject_id"] == str(world.viewer.id))  # type: ignore[union-attr]
        url = f"/api/v1/projects/{pid}/grants/{viewer_grant['id']}"
        assert (await http.delete(url)).status_code == 204
        assert (await http.delete(url)).status_code == 404
    async with client_for(app, world.viewer) as http:
        assert (await http.get(f"/api/v1/projects/{pid}")).status_code == 404
    async with client_for(app, world.maintainer) as http:
        assert (await http.delete(f"/api/v1/projects/{pid}")).status_code == 204
        assert (await http.get(f"/api/v1/projects/{pid}")).status_code == 404


async def test_grant_replace_statement_count_does_not_grow_with_subjects(app: FastAPI) -> None:
    world = await build_project_world(app)
    assert world.project is not None
    people = [await make_actor(app, f"extra{n}@example.com") for n in range(4)]
    async with services(app).sessionmaker() as db:
        for person in people:
            await OrgRepository(db).add_member(world.org.id, person.id, OrgRole.MEMBER)
        await db.commit()
    engine = services(app).sessionmaker.kw["bind"]
    statements: list[str] = []

    def record(*args: object) -> None:
        statements.append(str(args[2]))

    url = f"/api/v1/projects/{world.project.id}/grants"

    async def count(subjects: list[Actor]) -> int:
        body = [
            {"subject_type": "user", "subject_id": str(a.id), "role": "viewer"} for a in subjects
        ]
        async with client_for(app, world.admin) as http:
            await http.put(url, json=[])
            statements.clear()
            event.listen(engine.sync_engine, "before_cursor_execute", record)
            try:
                put = await http.put(url, json=body)
            finally:
                event.remove(engine.sync_engine, "before_cursor_execute", record)
        assert put.status_code == 200, put.text
        assert len(put.json()) == len(subjects)
        # Inserts grow with the grants added; reads must not grow with the subjects checked.
        return sum(1 for s in statements if s.lstrip().upper().startswith("SELECT"))

    assert await count(people) == await count(people[:1])
