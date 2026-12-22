"""Agent key scopes: sending scans, and reading results of the key's own project."""

from pathlib import Path

import pytest
from fastapi import FastAPI
from server_support.actors import client_for, services
from server_support.scans import agent_token, bearer, parsed_stack, stored_scan
from server_support.world import ProjectWorld, build_project_world
from sqlalchemy import select

from stackweight_server.db.models import AgentKey, AuditEvent
from stackweight_server.rbac.permissions import AgentKeyScope
from stackweight_server.repositories.projects import ProjectRepository


async def _create(app: FastAPI, world: ProjectWorld, **body: object) -> dict:  # type: ignore[type-arg]
    async with client_for(app, world.maintainer) as http:
        response = await http.post(
            f"/api/v1/projects/{world.project.id}/agent-keys",  # type: ignore[union-attr]
            json={"name": "ci", **body},
        )
    assert response.status_code == 201, response.text
    created: dict = response.json()  # type: ignore[type-arg]
    return created


async def test_default_scope_is_send_scans_only(app: FastAPI) -> None:
    world = await build_project_world(app)
    created = await _create(app, world)
    assert created["key"]["scopes"] == ["scan.submit"]
    async with client_for(app, world.maintainer) as http:
        listed = (await http.get(f"/api/v1/projects/{world.project.id}/agent-keys")).json()  # type: ignore[union-attr]
    assert listed[0]["scopes"] == ["scan.submit"]
    async with bearer(app, created["token"]) as http:
        whoami = (await http.get("/api/v1/agent/whoami")).json()
    assert whoami["scopes"] == ["scan.submit"]


async def test_scopes_chosen_listed_and_audited(app: FastAPI) -> None:
    world = await build_project_world(app)
    created = await _create(app, world, scopes=["results.read", "scan.submit", "results.read"])
    assert created["key"]["scopes"] == ["results.read", "scan.submit"]
    async with services(app).sessionmaker() as db:
        event = (
            await db.execute(select(AuditEvent).where(AuditEvent.action == "agent_key.created"))
        ).scalar_one()
    assert event.data["scopes"] == ["results.read", "scan.submit"]


@pytest.mark.parametrize("scopes", [[], ["admin"], ["scan.read"]])
async def test_bad_scopes_rejected(app: FastAPI, scopes: list[str]) -> None:
    world = await build_project_world(app)
    async with client_for(app, world.maintainer) as http:
        response = await http.post(
            f"/api/v1/projects/{world.project.id}/agent-keys",  # type: ignore[union-attr]
            json={"name": "ci", "scopes": scopes},
        )
    assert response.status_code == 422


async def test_existing_keys_keep_sending_scans(app: FastAPI) -> None:
    """A key stored before scopes existed reads as ``scan.submit`` (the migration's default)."""
    world = await build_project_world(app)
    token = await agent_token(app, world.project)  # type: ignore[arg-type]
    async with services(app).sessionmaker() as db:
        key = (await db.execute(select(AgentKey))).scalar_one()
    assert key.scopes == ["scan.submit"]
    async with bearer(app, token) as http:
        assert (await http.get("/api/v1/agent/whoami")).status_code == 200


def _read_urls(project_id: object, scan_id: object, scenario_id: object) -> list[str]:
    return [
        f"/api/v1/projects/{project_id}",
        f"/api/v1/projects/{project_id}/scans",
        f"/api/v1/scans/{scan_id}",
        f"/api/v1/scans/{scan_id}/graph",
        f"/api/v1/scans/{scan_id}/unknowns",
        f"/api/v1/scans/{scan_id}/scenarios",
        f"/api/v1/scenarios/{scenario_id}",
    ]


async def test_key_without_results_scope_gets_403_on_reads(app: FastAPI, tmp_path: Path) -> None:
    world = await build_project_world(app)
    scan, baseline = await stored_scan(app, world.project, parsed_stack(tmp_path))  # type: ignore[arg-type]
    token = await agent_token(app, world.project)  # type: ignore[arg-type]
    async with bearer(app, token) as http:
        for url in _read_urls(world.project.id, scan.id, baseline.id):  # type: ignore[union-attr]
            response = await http.get(url)
            assert response.status_code == 403, url
            assert response.json()["code"] == "agent_key_scope_missing", url
        evaluated = await http.post(f"/api/v1/scenarios/{baseline.id}/evaluate")
        assert evaluated.status_code == 403


async def test_results_scope_reads_own_project(app: FastAPI, tmp_path: Path) -> None:
    world = await build_project_world(app)
    scan, baseline = await stored_scan(app, world.project, parsed_stack(tmp_path))  # type: ignore[arg-type]
    token = await agent_token(app, world.project, (AgentKeyScope.RESULTS_READ,))  # type: ignore[arg-type]
    async with bearer(app, token) as http:
        for url in _read_urls(world.project.id, scan.id, baseline.id):  # type: ignore[union-attr]
            response = await http.get(url)
            assert response.status_code == 200, (url, response.text)
        project = (await http.get(f"/api/v1/projects/{world.project.id}")).json()  # type: ignore[union-attr]
        assert project["my_permissions"] == ["project.read", "scan.read"]
        assert project["mine"] is False
        evaluated = await http.post(f"/api/v1/scenarios/{baseline.id}/evaluate")
        assert evaluated.status_code == 200, evaluated.text
        assert evaluated.json()["estimate"]


async def test_results_scope_is_read_only(app: FastAPI, tmp_path: Path) -> None:
    world = await build_project_world(app)
    scan, baseline = await stored_scan(app, world.project, parsed_stack(tmp_path))  # type: ignore[arg-type]
    token = await agent_token(app, world.project, (AgentKeyScope.RESULTS_READ,))  # type: ignore[arg-type]
    pid = world.project.id  # type: ignore[union-attr]
    async with bearer(app, token) as http:
        writes = [
            await http.patch(f"/api/v1/projects/{pid}", json={"name": "x"}),
            await http.delete(f"/api/v1/projects/{pid}"),
            await http.get(f"/api/v1/projects/{pid}/agent-keys"),
            await http.post(f"/api/v1/projects/{pid}/agent-keys", json={"name": "more"}),
            await http.delete(f"/api/v1/scans/{scan.id}"),
            await http.post(f"/api/v1/scans/{scan.id}/scenarios", json={"name": "x", "spec": {}}),
            await http.delete(f"/api/v1/scenarios/{baseline.id}"),
            await http.post(
                f"/api/v1/projects/{pid}/scans/agent",
                content=b"{}",
                headers={"Content-Type": "application/json", "Content-Encoding": "gzip"},
            ),
        ]
    assert [r.status_code for r in writes] == [403] * len(writes)


async def test_results_scope_cannot_read_other_projects(app: FastAPI, tmp_path: Path) -> None:
    world = await build_project_world(app)
    async with services(app).sessionmaker() as db:
        other = await ProjectRepository(db).add(world.org.id, "Other", "other")
        await db.commit()
    scan, baseline = await stored_scan(app, other, parsed_stack(tmp_path))
    token = await agent_token(app, world.project, (AgentKeyScope.RESULTS_READ,))  # type: ignore[arg-type]
    async with bearer(app, token) as http:
        for url in _read_urls(other.id, scan.id, baseline.id):
            assert (await http.get(url)).status_code == 404, url
        assert (await http.get(f"/api/v1/orgs/{world.org.id}/projects")).status_code == 404
