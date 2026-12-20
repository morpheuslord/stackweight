import uuid
from pathlib import Path

import pytest
from fastapi import FastAPI
from server_support.actors import client_for, services
from server_support.scans import parsed_stack, stored_scan
from server_support.world import ProjectWorld, build_project_world
from sqlalchemy import select

from stackweight_server.db.models import AuditEvent, Scan, ScenarioRecord


@pytest.fixture
async def world(app: FastAPI) -> ProjectWorld:
    return await build_project_world(app)


@pytest.fixture
async def scan(app: FastAPI, world: ProjectWorld, tmp_path: Path) -> tuple[Scan, ScenarioRecord]:
    return await stored_scan(app, world.project, parsed_stack(tmp_path))  # type: ignore[arg-type]


async def _create(app: FastAPI, world: ProjectWorld, scan_id: uuid.UUID, **body: object) -> dict:  # type: ignore[type-arg]
    async with client_for(app, world.editor) as http:
        response = await http.post(
            f"/api/v1/scans/{scan_id}/scenarios", json={"name": "Bigger", **body}
        )
    assert response.status_code == 201, response.text
    assert response.headers["ETag"] == '"1"'
    created: dict = response.json()  # type: ignore[type-arg]
    return created


async def test_scenario_patch_stale_version_conflicts(
    app: FastAPI, world: ProjectWorld, scan: tuple[Scan, ScenarioRecord]
) -> None:
    scenario = await _create(app, world, scan[0].id)
    url = f"/api/v1/scenarios/{scenario['id']}"
    async with client_for(app, world.editor) as http:
        r1 = await http.patch(url, json={"name": "a"}, headers={"If-Match": '"1"'})
        assert r1.status_code == 200 and r1.headers["ETag"] == '"2"'
        r2 = await http.patch(url, json={"name": "b"}, headers={"If-Match": '"1"'})
        assert r2.status_code == 409 and r2.json()["current"]["version"] == 2
        assert r2.json()["current"]["name"] == "a"
        missing = await http.patch(url, json={"name": "c"})
        assert missing.status_code == 428
        bad = await http.patch(url, json={"name": "c"}, headers={"If-Match": "soon"})
        assert bad.status_code == 422


async def test_patch_replaces_spec(
    app: FastAPI, world: ProjectWorld, scan: tuple[Scan, ScenarioRecord]
) -> None:
    scenario = await _create(app, world, scan[0].id)
    spec = {
        "overrides": {"aws_instance.api": {"instance_type": "m5.large"}},
        "toggles": {"aws_vpc.main": False},
    }
    async with client_for(app, world.editor) as http:
        response = await http.patch(
            f"/api/v1/scenarios/{scenario['id']}", json={"spec": spec}, headers={"If-Match": '"1"'}
        )
        fetched = await http.get(f"/api/v1/scenarios/{scenario['id']}")
    assert response.status_code == 200, response.text
    body = fetched.json()
    assert fetched.headers["ETag"] == '"2"'
    assert body["spec"]["overrides"] == spec["overrides"]
    assert body["spec"]["toggles"] == spec["toggles"]
    async with services(app).sessionmaker() as db:
        actions = (await db.execute(select(AuditEvent.action))).scalars().all()
    assert {"scenario.created", "scenario.updated"} <= set(actions)


async def test_copy_from_scenario_and_list(
    app: FastAPI, world: ProjectWorld, scan: tuple[Scan, ScenarioRecord]
) -> None:
    spec = {"toggles": {"aws_vpc.main": False}}
    first = await _create(app, world, scan[0].id, spec=spec)
    copied = await _create(app, world, scan[0].id, from_scenario_id=first["id"])
    assert copied["spec"]["toggles"] == spec["toggles"]
    async with client_for(app, world.viewer) as http:
        listed = await http.get(f"/api/v1/scans/{scan[0].id}/scenarios")
    names = [s["name"] for s in listed.json()]
    assert names[0] == "Baseline" and listed.json()[0]["is_baseline"] is True
    assert len(names) == 3


async def test_baseline_cannot_be_changed_or_deleted(
    app: FastAPI, world: ProjectWorld, scan: tuple[Scan, ScenarioRecord]
) -> None:
    baseline = scan[1]
    url = f"/api/v1/scenarios/{baseline.id}"
    async with client_for(app, world.editor) as http:
        patched = await http.patch(
            url, json={"spec": {"toggles": {"a": False}}}, headers={"If-Match": '"1"'}
        )
        deleted = await http.delete(url)
        renamed = await http.patch(url, json={"name": "Start"}, headers={"If-Match": '"1"'})
    assert patched.status_code == 409 and deleted.status_code == 409
    assert renamed.status_code == 200


async def test_delete_scenario(
    app: FastAPI, world: ProjectWorld, scan: tuple[Scan, ScenarioRecord]
) -> None:
    scenario = await _create(app, world, scan[0].id)
    async with client_for(app, world.editor) as http:
        assert (await http.delete(f"/api/v1/scenarios/{scenario['id']}")).status_code == 204
        assert (await http.get(f"/api/v1/scenarios/{scenario['id']}")).status_code == 404


async def test_scenario_permissions(
    app: FastAPI, world: ProjectWorld, scan: tuple[Scan, ScenarioRecord]
) -> None:
    scenario = await _create(app, world, scan[0].id)
    url = f"/api/v1/scenarios/{scenario['id']}"
    async with client_for(app) as http:
        assert (await http.get(url)).status_code == 401
    async with client_for(app, world.viewer) as http:
        assert (await http.get(url)).status_code == 200
        create = await http.post(f"/api/v1/scans/{scan[0].id}/scenarios", json={"name": "x"})
        assert create.status_code == 403
        patch = await http.patch(url, json={"name": "x"}, headers={"If-Match": '"1"'})
        assert patch.status_code == 403
    async with client_for(app, world.other_admin) as http:
        assert (await http.get(url)).status_code == 404
        assert (await http.get(f"/api/v1/scans/{scan[0].id}/scenarios")).status_code == 404
