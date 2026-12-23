import io
import secrets
import uuid
import zipfile
from pathlib import Path

from fastapi import FastAPI
from server_support.actors import client_for, services
from server_support.scans import (
    MAIN_TF,
    agent_token,
    bearer,
    gzip_json,
    parsed_stack,
    queued,
    stack_zip,
    stored_scan,
    zip_bytes,
)
from server_support.world import ProjectWorld, build_project_world
from sqlalchemy import select

from stackweight_server.db.models import AuditEvent, ParsedStackRecord, Project, Scan
from stackweight_server.db.models.enums import ScanSource, ScanStatus
from stackweight_server.jobs.parse_job import run_parse
from stackweight_server.jobs.runtime import JobRuntime, upload_path
from stackweight_server.rbac.permissions import AgentKeyScope
from stackweight_server.repositories.scans import ScanRepository


async def _keep_uploads(app: FastAPI, world: ProjectWorld) -> None:
    async with services(app).sessionmaker() as db:
        project = await db.get(Project, world.project.id)  # type: ignore[union-attr]
        assert project is not None
        project.settings = {**(project.settings or {}), "retain_uploads": True}
        await db.commit()


async def _upload(app: FastAPI, world: ProjectWorld, body: bytes | None = None) -> str:
    """Upload as the editor and return the new scan's id."""
    async with client_for(app, world.editor) as http:
        response = await http.post(
            f"/api/v1/projects/{world.project.id}/scans/upload",  # type: ignore[union-attr]
            content=body or stack_zip(),
            headers={"Content-Type": "application/zip"},
        )
    assert response.status_code == 202, response.text
    return str(response.json()["id"])


async def _actions(app: FastAPI) -> list[AuditEvent]:
    async with services(app).sessionmaker() as db:
        return list((await db.execute(select(AuditEvent).order_by(AuditEvent.id))).scalars())


async def test_scans_are_numbered_and_numbers_survive_deletes(app: FastAPI, tmp_path: Path) -> None:
    world = await build_project_world(app)
    stack = parsed_stack(tmp_path)
    first, _ = await stored_scan(app, world.project, stack)  # type: ignore[arg-type]
    second, _ = await stored_scan(app, world.project, stack)  # type: ignore[arg-type]
    assert (first.number, second.number) == (1, 2)
    async with client_for(app, world.maintainer) as http:
        assert (await http.delete(f"/api/v1/scans/{second.id}")).status_code == 204
    third, _ = await stored_scan(app, world.project, stack)  # type: ignore[arg-type]
    assert third.number == 3
    async with client_for(app, world.viewer) as http:
        listed = (await http.get(f"/api/v1/projects/{world.project.id}/scans")).json()  # type: ignore[union-attr]
    assert [(s["number"], s["display_name"]) for s in listed] == [
        (3, "Scan #3"),
        (1, "Scan #1"),
    ]


async def test_rename_scan_needs_scan_update_and_is_audited(app: FastAPI, tmp_path: Path) -> None:
    world = await build_project_world(app)
    scan, _ = await stored_scan(app, world.project, parsed_stack(tmp_path))  # type: ignore[arg-type]
    url = f"/api/v1/scans/{scan.id}"
    async with client_for(app, world.viewer) as http:
        assert (await http.patch(url, json={"name": "x"})).status_code == 403
    async with client_for(app, world.other_admin) as http:
        assert (await http.patch(url, json={"name": "x"})).status_code == 404
    async with client_for(app, world.editor) as http:
        renamed = await http.patch(url, json={"name": "  Before the cache  "})
        too_long = await http.patch(url, json={"name": "x" * 201})
        extra = await http.patch(url, json={"name": "x", "number": 9})
        reset = await http.patch(url, json={"name": " "})
    assert renamed.status_code == 200, renamed.text
    assert renamed.json()["name"] == "Before the cache"
    assert renamed.json()["display_name"] == "Before the cache"
    assert too_long.status_code == 422 and extra.status_code == 422
    assert reset.json()["name"] is None and reset.json()["display_name"] == "Scan #1"
    renames = [e for e in await _actions(app) if e.action == "scan.renamed"]
    assert [e.data for e in renames] == [
        {"number": 1, "from": None, "to": "Before the cache"},
        {"number": 1, "from": "Before the cache", "to": None},
    ]


async def test_uploader_deletes_own_scan_but_not_others(app: FastAPI, tmp_path: Path) -> None:
    world = await build_project_world(app)
    own = await _upload(app, world)
    other, _ = await stored_scan(app, world.project, parsed_stack(tmp_path))  # type: ignore[arg-type]
    archive = upload_path(services(app).settings, own)
    assert archive.exists()
    async with client_for(app, world.editor) as http:
        assert (await http.delete(f"/api/v1/scans/{other.id}")).status_code == 403
        assert (await http.delete(f"/api/v1/scans/{own}")).status_code == 204
        assert (await http.get(f"/api/v1/scans/{own}")).status_code == 404
    assert not archive.exists()
    deleted = [e for e in await _actions(app) if e.action == "scan.deleted"]
    assert deleted[0].data == {"number": 1, "name": None, "source": "upload"}
    async with client_for(app, world.viewer) as http:
        assert (await http.delete(f"/api/v1/scans/{other.id}")).status_code == 403


async def test_files_of_agent_scan_and_unkept_upload_are_unavailable(
    app: FastAPI, tmp_path: Path
) -> None:
    world = await build_project_world(app)
    agent, _ = await stored_scan(app, world.project, parsed_stack(tmp_path))  # type: ignore[arg-type]
    async with services(app).sessionmaker() as db:
        upload = await ScanRepository(db).add(world.project.id, ScanSource.UPLOAD)  # type: ignore[union-attr]
        await db.commit()
    async with client_for(app, world.editor) as http:
        from_agent = (await http.get(f"/api/v1/scans/{agent.id}/files")).json()
        not_kept = (await http.get(f"/api/v1/scans/{upload.id}/files")).json()
        content = await http.get(f"/api/v1/scans/{agent.id}/files/content?path=main.tf")
        revise = await http.post(
            f"/api/v1/scans/{agent.id}/revisions",
            json={"changes": [{"path": "main.tf", "content": ""}]},
        )
    assert from_agent["available"] is False and from_agent["unavailable_reason"] == "agent"
    assert from_agent["files"] == [] and from_agent["keeps_uploads"] is False
    assert not_kept["unavailable_reason"] == "not_kept"
    assert content.status_code == 404
    assert revise.status_code == 409
    assert revise.json()["reason"] == "agent"


async def test_list_and_read_files_of_kept_upload(app: FastAPI) -> None:
    world = await build_project_world(app)
    await _keep_uploads(app, world)
    body = zip_bytes(
        {
            "main.tf": MAIN_TF,
            "env/prod.tfvars": 'size = "t3.large"\n',
            "README.md": "not read by the parsers",
            "big.tf": "# " + secrets.token_hex(600_000),
        }
    )
    scan_id = await _upload(app, world, body)
    files_url = f"/api/v1/scans/{scan_id}/files"
    async with client_for(app, world.viewer) as http:
        assert (await http.get(files_url)).status_code == 403
    async with client_for(app, world.editor) as http:
        listed = (await http.get(files_url)).json()
        main = await http.get(f"{files_url}/content", params={"path": "main.tf"})
        big = await http.get(f"{files_url}/content", params={"path": "big.tf"})
        escape = await http.get(f"{files_url}/content", params={"path": "../main.tf"})
        absent = await http.get(f"{files_url}/content", params={"path": "none.tf"})
    assert listed["available"] is True and listed["keeps_uploads"] is True
    assert [(f["path"], f["editable"]) for f in listed["files"]] == [
        ("big.tf", False),
        ("env/prod.tfvars", True),
        ("main.tf", True),
    ]
    assert main.json() == {"path": "main.tf", "content": MAIN_TF}
    assert big.status_code == 422
    assert escape.status_code == 422 and escape.json()["code"] == "invalid_path"
    assert absent.status_code == 404


async def test_revision_makes_a_linked_scan_parsed_through_the_pipeline(app: FastAPI) -> None:
    world = await build_project_world(app)
    await _keep_uploads(app, world)
    parent = await _upload(app, world, zip_bytes({"main.tf": MAIN_TF, "old.tf": "# old\n"}))
    edited = MAIN_TF.replace('"t3.micro"', '"t3.large"')
    async with client_for(app, world.editor) as http:
        response = await http.post(
            f"/api/v1/scans/{parent}/revisions",
            json={
                "changes": [
                    {"path": "main.tf", "content": edited},
                    {"path": "extra/vars.tfvars", "content": "a = 1\n"},
                ],
                "deleted": ["old.tf"],
                "name": "Bigger API",
            },
        )
    assert response.status_code == 202, response.text
    child = response.json()
    assert child["parent_scan_id"] == parent
    assert child["number"] == 2 and child["display_name"] == "Bigger API"
    assert child["status"] == "queued" and child["source"] == "upload"
    assert child["web_url"].endswith(f"/scans/{child['id']}")
    assert ("parse_upload", (child["id"],)) in queued(app)
    archive = upload_path(services(app).settings, child["id"])
    with zipfile.ZipFile(io.BytesIO(archive.read_bytes())) as zf:
        assert sorted(zf.namelist()) == ["extra/vars.tfvars", "main.tf"]
        assert zf.read("main.tf").decode() == edited

    await run_parse(JobRuntime.from_services(services(app)), uuid.UUID(child["id"]))
    async with services(app).sessionmaker() as db:
        scan = await db.get(Scan, uuid.UUID(child["id"]))
        stack = (
            await db.execute(
                select(ParsedStackRecord).where(ParsedStackRecord.scan_id == scan.id)  # type: ignore[union-attr]
            )
        ).scalar_one()
    assert scan is not None and scan.status is ScanStatus.EVALUATING
    api = next(r for r in stack.document["resources"] if r["address"] == "aws_instance.api")
    assert api["attributes"]["instance_type"]["value"] == "t3.large"
    revised = [e for e in await _actions(app) if e.action == "scan.revised"]
    assert revised[0].data["changed"] == ["extra/vars.tfvars", "main.tf"]
    assert revised[0].data["deleted"] == ["old.tf"]

    async with client_for(app, world.maintainer) as http:
        assert (await http.delete(f"/api/v1/scans/{parent}")).status_code == 204
        kept = (await http.get(f"/api/v1/scans/{child['id']}")).json()
    assert kept["parent_scan_id"] is None and kept["number"] == 2


async def test_revision_refuses_unsafe_or_empty_edits(app: FastAPI) -> None:
    world = await build_project_world(app)
    await _keep_uploads(app, world)
    parent = await _upload(app, world)
    url = f"/api/v1/scans/{parent}/revisions"

    def change(path: str, content: str = "x = 1\n") -> dict[str, object]:
        return {"changes": [{"path": path, "content": content}]}

    async with client_for(app, world.viewer) as http:
        assert (await http.post(url, json=change("main.tf"))).status_code == 403
    async with client_for(app, world.editor) as http:
        bad = [
            await http.post(url, json=change(path))
            for path in ("../evil.tf", "/etc/x.tf", "a\\b.tf", "a//b.tf", "run.sh", "C:/x.tf")
        ]
        empty = await http.post(url, json={})
        missing = await http.post(url, json={"deleted": ["none.tf"]})
        everything = await http.post(url, json={"deleted": ["main.tf"]})
        collide = await http.post(url, json=change("MAIN.tf"))
        both = await http.post(url, json={**change("main.tf"), "deleted": ["main.tf"]})
    assert [r.status_code for r in bad] == [422] * len(bad)
    assert empty.status_code == 422 and empty.json()["code"] == "no_changes"
    assert missing.status_code == 422
    assert everything.status_code == 422
    assert collide.status_code == 422
    assert both.status_code == 422
    async with services(app).sessionmaker() as db:
        assert len((await db.execute(select(Scan))).scalars().all()) == 1
    leftovers = [p.name for p in services(app).settings.upload_dir.iterdir()]
    assert leftovers == [f"{parent}.zip"]


async def test_revision_over_upload_limit_is_413(app: FastAPI) -> None:
    world = await build_project_world(app)
    await _keep_uploads(app, world)
    parent = await _upload(app, world)
    services(app).settings.max_upload_bytes = 2000
    async with client_for(app, world.editor) as http:
        response = await http.post(
            f"/api/v1/scans/{parent}/revisions",
            json={"changes": [{"path": "main.tf", "content": "# " + "y" * 5000}]},
        )
    assert response.status_code == 413
    leftovers = [p.name for p in services(app).settings.upload_dir.iterdir()]
    assert leftovers == [f"{parent}.zip"]


async def test_agent_key_manages_scans_only_with_its_scope(app: FastAPI, tmp_path: Path) -> None:
    world = await build_project_world(app)
    scan, _ = await stored_scan(app, world.project, parsed_stack(tmp_path))  # type: ignore[arg-type]
    plain = await agent_token(app, world.project, (AgentKeyScope.SCAN_SUBMIT,))  # type: ignore[arg-type]
    manage = await agent_token(
        app,
        world.project,  # type: ignore[arg-type]
        (AgentKeyScope.SCAN_SUBMIT, AgentKeyScope.RESULTS_READ, AgentKeyScope.SCANS_MANAGE),
    )
    async with bearer(app, plain) as http:
        refused = await http.patch(f"/api/v1/scans/{scan.id}", json={"name": "ci"})
        files = await http.get(f"/api/v1/scans/{scan.id}/files")
    assert refused.status_code == 403 and refused.json()["code"] == "agent_key_scope_missing"
    assert files.status_code == 403
    async with bearer(app, manage) as http:
        listed = await http.get(f"/api/v1/projects/{world.project.id}/scans")  # type: ignore[union-attr]
        renamed = await http.patch(f"/api/v1/scans/{scan.id}", json={"name": "ci"})
        deleted = await http.delete(f"/api/v1/scans/{scan.id}")
    assert listed.status_code == 200 and renamed.json()["name"] == "ci"
    assert deleted.status_code == 204
    other, _ = await stored_scan(app, world.project, parsed_stack(tmp_path))  # type: ignore[arg-type]
    only_manage = await agent_token(app, world.project, (AgentKeyScope.SCANS_MANAGE,))  # type: ignore[arg-type]
    async with bearer(app, only_manage) as http:
        assert (await http.get(f"/api/v1/scans/{other.id}")).status_code == 403
        assert (
            await http.patch(f"/api/v1/scans/{other.id}", json={"name": "x"})
        ).status_code == 200
        assert (await http.delete(f"/api/v1/scans/{other.id}")).status_code == 204


async def test_agent_submit_answers_with_the_web_page(app: FastAPI, tmp_path: Path) -> None:
    world = await build_project_world(app)
    token = await agent_token(app, world.project)  # type: ignore[arg-type]
    body = gzip_json(parsed_stack(tmp_path).to_canonical_json())
    async with bearer(app, token) as http:
        response = await http.post(
            f"/api/v1/projects/{world.project.id}/scans/agent",  # type: ignore[union-attr]
            content=body,
            headers={"Content-Type": "application/gzip"},
        )
    assert response.status_code == 202, response.text
    scan = response.json()
    org = world.org.slug  # type: ignore[attr-defined]
    project = world.project.slug  # type: ignore[union-attr]
    base = str(services(app).settings.public_base_url).rstrip("/")
    assert scan["web_url"] == f"{base}/{org}/p/{project}/scans/{scan['id']}"
    assert "/api/v1/" not in scan["web_url"]
