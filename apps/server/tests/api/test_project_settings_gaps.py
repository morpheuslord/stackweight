"""Project default regions and display currency, project deletion, and "mine"."""

import asyncio
from pathlib import Path

from fastapi import FastAPI
from server_support.actors import client_for, services
from server_support.scans import agent_token, bearer, parsed_stack, stored_scan
from server_support.world import build_project_world, build_world
from sqlalchemy import func, select

from stackweight_server.db.models import AgentKey, AuditEvent, Scan, ScenarioRecord
from stackweight_server.jobs.runtime import upload_path
from stackweight_server.rbac.permissions import ProjectRole, SubjectType
from stackweight_server.repositories.orgs import TeamRepository
from stackweight_server.repositories.projects import GrantRepository, GrantSpec


async def test_default_regions_and_currency_settings(app: FastAPI) -> None:
    world = await build_project_world(app)
    url = f"/api/v1/projects/{world.project.id}"  # type: ignore[union-attr]
    async with client_for(app, world.maintainer) as http:
        fresh = (await http.get(url)).json()["settings"]
        assert fresh["default_regions"] == {}
        assert fresh["display_currency"] == "USD"
        ok = await http.patch(
            url, json={"settings": {"default_regions": {"aws": "ap-south-1", "gcp": "asia-south1"}}}
        )
        assert ok.status_code == 200, ok.text
        assert ok.json()["settings"]["default_regions"] == {
            "aws": "ap-south-1",
            "gcp": "asia-south1",
        }
        for bad in (
            {"default_regions": {"aws": "AP South"}},
            {"default_regions": {"oracle": "x-1"}},
            {"display_currency": "EUR"},
        ):
            assert (await http.patch(url, json={"settings": bad})).status_code == 422, bad
        cleared = await http.patch(
            url, json={"settings": {"default_regions": {"aws": "us-east-1"}}}
        )
        assert cleared.json()["settings"]["default_regions"] == {"aws": "us-east-1"}
    async with client_for(app, world.editor) as http:
        refused = await http.patch(url, json={"settings": {"default_regions": {}}})
        assert refused.status_code == 403
    async with services(app).sessionmaker() as db:
        changed = (
            await db.execute(select(AuditEvent.data).where(AuditEvent.action == "project.updated"))
        ).scalars()
        assert {"changed": ["settings.default_regions"]} in list(changed)


async def test_default_region_changes_the_evaluation(app: FastAPI, tmp_path: Path) -> None:
    world = await build_project_world(app)
    scan, _ = await stored_scan(app, world.project, parsed_stack(tmp_path))  # type: ignore[arg-type]
    url = f"/api/v1/scans/{scan.id}/evaluate"
    async with client_for(app, world.maintainer) as http:
        before = (await http.post(url, json={})).json()["input_hash"]
        await http.patch(
            f"/api/v1/projects/{world.project.id}",  # type: ignore[union-attr]
            json={"settings": {"default_regions": {"aws": "eu-west-1"}}},
        )
        after = (await http.post(url, json={})).json()["input_hash"]
        await http.patch(
            f"/api/v1/projects/{world.project.id}",  # type: ignore[union-attr]
            json={"settings": {"default_regions": {}}},
        )
        again = (await http.post(url, json={})).json()["input_hash"]
    assert before != after
    assert again == before


async def test_delete_project_removes_everything(app: FastAPI, tmp_path: Path) -> None:
    world = await build_project_world(app)
    project = world.project
    assert project is not None
    scans = [(await stored_scan(app, project, parsed_stack(tmp_path)))[0] for _ in range(2)]
    token = await agent_token(app, project)
    kept = [upload_path(services(app).settings, s.id) for s in scans]
    for path in kept:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"PK")
    url = f"/api/v1/projects/{project.id}"
    async with client_for(app, world.editor) as http:
        assert (await http.delete(url)).status_code == 403
    async with client_for(app, world.viewer) as http:
        assert (await http.delete(url)).status_code == 403
    async with client_for(app, world.maintainer) as http:
        assert (await http.delete(url)).status_code == 204
        assert (await http.get(url)).status_code == 404
    assert not any(path.exists() for path in kept)
    async with services(app).sessionmaker() as db:
        for model in (Scan, ScenarioRecord, AgentKey):
            count = (await db.execute(select(func.count()).select_from(model))).scalar_one()
            assert count == 0, model
        event = (
            await db.execute(select(AuditEvent).where(AuditEvent.action == "project.deleted"))
        ).scalar_one()
    assert event.org_id == world.org.id
    assert event.actor_id == world.maintainer.id  # type: ignore[union-attr]
    assert event.data == {"slug": "api", "name": "Api", "scans": 2, "agent_keys": 1}
    async with bearer(app, token) as http:
        assert (await http.get("/api/v1/agent/whoami")).status_code == 401


async def test_org_admin_can_delete_and_member_cannot(app: FastAPI) -> None:
    world = await build_project_world(app)
    url = f"/api/v1/projects/{world.project.id}"  # type: ignore[union-attr]
    async with client_for(app, world.member) as http:
        assert (await http.delete(url)).status_code == 404
    async with client_for(app, world.other_admin) as http:
        assert (await http.delete(url)).status_code == 404
    async with client_for(app, world.admin) as http:
        assert (await http.delete(url)).status_code == 204


async def test_mine_is_created_or_directly_granted(app: FastAPI) -> None:
    world = await build_world(app, {"members_can_create_projects": True})
    base = f"/api/v1/orgs/{world.org.id}/projects"
    async with client_for(app, world.admin) as http:
        made = (await http.post(base, json={"name": "Admin made", "slug": "admin-made"})).json()
        assert made["mine"] is True
        assert made["created_by"] == str(world.admin.id)
        granted = (await http.post(base, json={"name": "Granted", "slug": "granted"})).json()
        by_team = (await http.post(base, json={"name": "By team", "slug": "by-team"})).json()
    async with client_for(app, world.member) as http:
        own = (await http.post(base, json={"name": "Member made", "slug": "member-made"})).json()
        assert own["mine"] is True
    async with services(app).sessionmaker() as db:
        team = await TeamRepository(db).add(world.org.id, "Platform")
        await TeamRepository(db).add_member(team.id, world.owner.id)
        grants = GrantRepository(db)
        await grants.replace(
            granted["id"], [GrantSpec(SubjectType.USER, world.owner.id, ProjectRole.VIEWER)]
        )
        await grants.replace(
            by_team["id"], [GrantSpec(SubjectType.TEAM, team.id, ProjectRole.EDITOR)]
        )
        await db.commit()
    async with client_for(app, world.owner) as http:
        listed = {p["slug"]: p["mine"] for p in (await http.get(base)).json()}
        assert listed == {
            "admin-made": False,
            "by-team": False,
            "granted": True,
            "member-made": False,
        }
        one = (await http.get(f"/api/v1/projects/{granted['id']}")).json()
        assert one["mine"] is True
    async with client_for(app, world.admin) as http:
        listed = {p["slug"]: p["mine"] for p in (await http.get(base)).json()}
    assert listed == {"admin-made": True, "by-team": True, "granted": True, "member-made": False}


async def test_estimate_month_and_viewers_settings(app: FastAPI, tmp_path: Path) -> None:
    world = await build_project_world(app)
    url = f"/api/v1/projects/{world.project.id}"  # type: ignore[union-attr]
    scan, _ = await stored_scan(app, world.project, parsed_stack(tmp_path))  # type: ignore[arg-type]
    evaluate = f"/api/v1/scans/{scan.id}/evaluate"
    async with client_for(app, world.maintainer) as http:
        fresh = (await http.get(url)).json()["settings"]
        assert fresh["estimate_month"] == 1
        assert fresh["viewers"] is None
        before = (await http.post(evaluate, json={})).json()["input_hash"]
        ok = await http.patch(
            url,
            json={"settings": {"estimate_month": 12, "viewers": {"india": 0.7, "europe": 0.3}}},
        )
        assert ok.status_code == 200, ok.text
        assert ok.json()["settings"]["estimate_month"] == 12
        assert ok.json()["settings"]["viewers"] == {"india": 0.7, "europe": 0.3}
        after = (await http.post(evaluate, json={})).json()["input_hash"]
        # A scenario's own month wins over the project's.
        own = await http.post(evaluate, json={"load_inputs": {"month": 3}})
        assert own.status_code == 200, own.text
        for bad in (
            {"estimate_month": 0},
            {"estimate_month": 121},
            {"viewers": {"india": 0.5}},
            {"viewers": {"mars": 1.0}},
        ):
            assert (await http.patch(url, json={"settings": bad})).status_code == 422, bad
    assert before != after
    assert own.json()["input_hash"] not in (before, after)


async def test_settings_changed_at_the_same_moment_are_all_kept(app: FastAPI) -> None:
    world = await build_project_world(app)
    project = f"/api/v1/projects/{world.project.id}"  # type: ignore[union-attr]
    wanted = {
        project: {
            "retain_uploads": True,
            "estimate_month": 7,
            "month_hours": 200,
            "accept_agent_code": True,
            "apply_free_allowances": False,
        },
        f"/api/v1/orgs/{world.org.id}": {"ai_explanations": True, "allow_sso_signup": True},
    }
    async with client_for(app, world.owner) as http:
        for url, settings in wanted.items():
            answers = await asyncio.gather(
                *(http.patch(url, json={"settings": {k: v}}) for k, v in settings.items())
            )
            assert [a.status_code for a in answers] == [200] * len(settings), answers[0].text
            kept = (await http.get(url)).json()["settings"]
            assert {k: kept[k] for k in settings} == settings
