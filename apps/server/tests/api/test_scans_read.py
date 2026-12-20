from pathlib import Path

from fastapi import FastAPI
from server_support.actors import client_for, services
from server_support.scans import parsed_stack, stored_scan
from server_support.world import build_project_world

from stackweight_server.jobs.runtime import upload_path


async def test_graph_view_groups_and_hulls(app: FastAPI, tmp_path: Path) -> None:
    world = await build_project_world(app)
    scan, baseline = await stored_scan(app, world.project, parsed_stack(tmp_path))  # type: ignore[arg-type]
    async with client_for(app, world.viewer) as http:
        before = (await http.get(f"/api/v1/scans/{scan.id}/graph")).json()
        await http.post(f"/api/v1/scenarios/{baseline.id}/evaluate")
        after = (await http.get(f"/api/v1/scans/{scan.id}/graph")).json()
    resources = {r["address"]: r for r in before["resources"]}
    assert resources["aws_instance.api"]["security_groups"] == ["aws_security_group.web"]
    assert resources["aws_instance.api"]["state"] is None
    assert before["security_group_hulls"] == {"aws_security_group.web": ["aws_instance.api"]}
    assert before["groups"][0]["kind"] == "provider"
    assert before["edges"]
    states = {r["address"]: r["state"] for r in after["resources"]}
    assert states["aws_instance.api"] is not None


async def test_unknowns_endpoint_lists_fillable(app: FastAPI, tmp_path: Path) -> None:
    world = await build_project_world(app)
    stack = parsed_stack(tmp_path)
    unknown = {
        "address": "aws_instance.api",
        "attribute": "instance_type",
        "reason": "variable has no value",
        "fillable": True,
        "variable": "size",
    }
    stack = stack.model_validate(
        {**stack.model_dump(mode="json"), "unknowns": [unknown, {**unknown, "fillable": False}]}
    )
    scan, _ = await stored_scan(app, world.project, stack)  # type: ignore[arg-type]
    async with client_for(app, world.viewer) as http:
        response = await http.get(f"/api/v1/scans/{scan.id}/unknowns")
    assert response.status_code == 200
    body = response.json()
    assert body["fillable_count"] == 1
    assert body["unknowns"][0]["variable"] == "size"


async def test_list_get_and_delete_scans(app: FastAPI, tmp_path: Path) -> None:
    world = await build_project_world(app)
    scan, _ = await stored_scan(app, world.project, parsed_stack(tmp_path))  # type: ignore[arg-type]
    kept = upload_path(services(app).settings, scan.id)
    kept.parent.mkdir(parents=True, exist_ok=True)
    kept.write_bytes(b"PK")
    project_scans = f"/api/v1/projects/{world.project.id}/scans"  # type: ignore[union-attr]
    async with client_for(app, world.viewer) as http:
        listed = await http.get(project_scans)
        got = await http.get(f"/api/v1/scans/{scan.id}")
        refused = await http.delete(f"/api/v1/scans/{scan.id}")
    assert [s["id"] for s in listed.json()] == [str(scan.id)]
    assert got.json()["stats"]["resources"] == 4
    assert refused.status_code == 403
    async with client_for(app, world.other_admin) as http:
        assert (await http.get(f"/api/v1/scans/{scan.id}")).status_code == 404
        assert (await http.get(project_scans)).status_code == 404
    async with client_for(app, world.maintainer) as http:
        assert (await http.delete(f"/api/v1/scans/{scan.id}")).status_code == 204
        assert (await http.get(f"/api/v1/scans/{scan.id}")).status_code == 404
    assert not kept.exists()
