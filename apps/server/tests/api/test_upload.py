import uuid

from fastapi import FastAPI
from server_support.actors import client_for, services
from server_support.scans import queued, stack_zip
from server_support.world import build_project_world
from sqlalchemy import select

from stackweight_server.db.models import AuditEvent, Scan
from stackweight_server.jobs.runtime import upload_path


def _upload_url(world: object) -> str:
    return f"/api/v1/projects/{world.project.id}/scans/upload"  # type: ignore[attr-defined]


async def test_upload_queues_parse_and_keeps_file(app: FastAPI) -> None:
    world = await build_project_world(app)
    body = stack_zip()
    async with client_for(app, world.editor) as http:
        response = await http.post(
            _upload_url(world), content=body, headers={"Content-Type": "application/zip"}
        )
    assert response.status_code == 202, response.text
    scan = response.json()
    assert scan["status"] == "queued" and scan["source"] == "upload"
    svc = services(app)
    saved = upload_path(svc.settings, scan["id"])
    assert saved.read_bytes() == body
    assert queued(app) == [("parse_upload", (scan["id"],))]
    event = await svc.events.last(uuid.UUID(scan["id"]))
    assert event is not None and event.stage == "queued"
    async with svc.sessionmaker() as db:
        actions = (await db.execute(select(AuditEvent.action))).scalars().all()
    assert "scan.created" in actions


async def test_upload_multipart_field(app: FastAPI) -> None:
    world = await build_project_world(app)
    async with client_for(app, world.editor) as http:
        response = await http.post(
            _upload_url(world), files={"file": ("stack.zip", stack_zip(), "application/zip")}
        )
    assert response.status_code == 202, response.text


async def test_upload_multipart_without_file_field_400(app: FastAPI) -> None:
    world = await build_project_world(app)
    async with client_for(app, world.editor) as http:
        response = await http.post(_upload_url(world), files={"other": ("a.zip", stack_zip())})
    assert response.status_code == 400


async def test_upload_over_limit_413_and_file_removed(app: FastAPI) -> None:
    svc = services(app)
    svc.settings.max_upload_bytes = 1000
    world = await build_project_world(app)

    async def chunks():  # type: ignore[no-untyped-def]
        yield b"PK\x03\x04" + b"x" * 600
        yield b"y" * 600

    async with client_for(app, world.editor) as http:
        response = await http.post(
            _upload_url(world), content=chunks(), headers={"Content-Type": "application/zip"}
        )
    assert response.status_code == 413
    assert response.headers["content-type"] == "application/problem+json"
    directory = svc.settings.upload_dir
    assert not directory.exists() or list(directory.iterdir()) == []
    async with svc.sessionmaker() as db:
        assert (await db.execute(select(Scan))).first() is None


async def test_upload_declared_length_over_limit_413(app: FastAPI) -> None:
    svc = services(app)
    svc.settings.max_upload_bytes = 10
    world = await build_project_world(app)
    async with client_for(app, world.editor) as http:
        response = await http.post(
            _upload_url(world), content=stack_zip(), headers={"Content-Type": "application/zip"}
        )
    assert response.status_code == 413


async def test_upload_not_zip_415(app: FastAPI) -> None:
    world = await build_project_world(app)
    async with client_for(app, world.editor) as http:
        wrong_bytes = await http.post(
            _upload_url(world), content=b"not a zip", headers={"Content-Type": "application/zip"}
        )
        wrong_type = await http.post(
            _upload_url(world), content=stack_zip(), headers={"Content-Type": "text/plain"}
        )
    assert wrong_bytes.status_code == 415
    assert wrong_type.status_code == 415
    directory = services(app).settings.upload_dir
    assert not directory.exists() or list(directory.iterdir()) == []


async def test_upload_permissions(app: FastAPI) -> None:
    world = await build_project_world(app)
    async with client_for(app) as anonymous:
        assert (await anonymous.post(_upload_url(world), content=b"x")).status_code == 401
    async with client_for(app, world.viewer) as http:
        assert (await http.post(_upload_url(world), content=stack_zip())).status_code == 403
    async with client_for(app, world.other_admin) as http:
        assert (await http.post(_upload_url(world), content=stack_zip())).status_code == 404
