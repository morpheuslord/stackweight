import json
import uuid
import zlib
from pathlib import Path

from fastapi import FastAPI
from server_support.actors import services
from server_support.scans import agent_token, bearer, gzip_json, parsed_stack, queued
from server_support.world import build_project_world
from sqlalchemy import select

from stackweight_server.db.models import ParsedStackRecord, Scan, ScenarioRecord
from stackweight_server.db.models.enums import ScanSource, ScanStatus
from stackweight_server.repositories.projects import ProjectRepository


def _url(project_id: object) -> str:
    return f"/api/v1/projects/{project_id}/scans/agent"


def _payload(tmp_path: Path, **changes: object) -> bytes:
    document = parsed_stack(tmp_path).model_dump(mode="json")
    document.update(changes)
    return json.dumps(document).encode()


async def test_agent_submit_stores_stack_and_queues_evaluation(
    app: FastAPI, tmp_path: Path
) -> None:
    world = await build_project_world(app)
    token = await agent_token(app, world.project)  # type: ignore[arg-type]
    async with bearer(app, token) as http:
        response = await http.post(
            _url(world.project.id),  # type: ignore[union-attr]
            content=gzip_json(_payload(tmp_path)),
            headers={"Content-Type": "application/gzip"},
        )
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["source"] == ScanSource.AGENT and body["status"] == ScanStatus.EVALUATING
    assert body["stats"]["resources"] == 4
    async with services(app).sessionmaker() as db:
        baseline = (await db.execute(select(ScenarioRecord))).scalar_one()
        assert baseline.is_baseline
        assert (await db.execute(select(ParsedStackRecord))).scalar_one()
    assert queued(app) == [("evaluate_scenario", (str(baseline.id), True))]


async def test_agent_gzip_bomb_413(app: FastAPI, tmp_path: Path) -> None:
    svc = services(app)
    svc.settings.max_agent_payload_decompressed_bytes = 100_000
    world = await build_project_world(app)
    token = await agent_token(app, world.project)  # type: ignore[arg-type]
    gz = zlib.compressobj(9, zlib.DEFLATED, 16 + zlib.MAX_WBITS)
    bomb = gz.compress(b"\0" * 10_000_000) + gz.flush()
    assert len(bomb) < 100_000
    async with bearer(app, token) as http:
        response = await http.post(_url(world.project.id), content=bomb)  # type: ignore[union-attr]
    assert response.status_code == 413
    assert response.json()["code"] == "payload_too_large"
    async with svc.sessionmaker() as db:
        assert (await db.execute(select(Scan))).first() is None


async def test_agent_compressed_over_limit_413(app: FastAPI, tmp_path: Path) -> None:
    services(app).settings.max_agent_payload_bytes = 50
    world = await build_project_world(app)
    token = await agent_token(app, world.project)  # type: ignore[arg-type]
    async with bearer(app, token) as http:
        response = await http.post(
            _url(world.project.id),  # type: ignore[union-attr]
            content=gzip_json(_payload(tmp_path)),
        )
    assert response.status_code == 413


async def test_agent_not_gzip_400(app: FastAPI) -> None:
    world = await build_project_world(app)
    token = await agent_token(app, world.project)  # type: ignore[arg-type]
    async with bearer(app, token) as http:
        response = await http.post(_url(world.project.id), content=b"{}")  # type: ignore[union-attr]
    assert response.status_code == 400


async def test_agent_schema_violation_422(app: FastAPI, tmp_path: Path) -> None:
    world = await build_project_world(app)
    token = await agent_token(app, world.project)  # type: ignore[arg-type]
    url = _url(world.project.id)  # type: ignore[union-attr]
    async with bearer(app, token) as http:
        extra = await http.post(url, content=gzip_json(_payload(tmp_path, surprise=1)))
        version = await http.post(url, content=gzip_json(_payload(tmp_path, schema_version="9")))
        not_json = await http.post(url, content=gzip_json(b"{nope"))
    assert extra.status_code == 422
    assert extra.json()["code"] == "schema_violation"
    assert "surprise" in json.dumps(extra.json()["errors"])
    assert "Traceback" not in extra.text
    assert version.status_code == 422
    assert version.json()["code"] == "unsupported_schema_version"
    assert not_json.status_code == 422


async def test_agent_unknown_type_flagged_not_priced(app: FastAPI, tmp_path: Path) -> None:
    world = await build_project_world(app)
    token = await agent_token(app, world.project)  # type: ignore[arg-type]
    document = parsed_stack(tmp_path).model_dump(mode="json")
    strange = dict(document["resources"][0])
    strange["address"] = "made_up_thing.x"
    strange["type"] = "made_up_thing"
    document["resources"].append(strange)
    async with bearer(app, token) as http:
        response = await http.post(
            _url(world.project.id),  # type: ignore[union-attr]
            content=gzip_json(json.dumps(document).encode()),
        )
    assert response.status_code == 202, response.text
    async with services(app).sessionmaker() as db:
        stored = (await db.execute(select(ParsedStackRecord))).scalar_one()
    warnings = stored.document["warnings"]
    assert any(w["code"] == "unknown_type" and "made_up_thing" in w["message"] for w in warnings)


async def test_agent_key_for_other_project_404(app: FastAPI, tmp_path: Path) -> None:
    world = await build_project_world(app)
    async with services(app).sessionmaker() as db:
        other = await ProjectRepository(db).add(world.org.id, "Other", "other")
        await db.commit()
    token = await agent_token(app, other)
    async with bearer(app, token) as http:
        response = await http.post(
            _url(world.project.id),  # type: ignore[union-attr]
            content=gzip_json(_payload(tmp_path)),
        )
        missing = await http.post(_url(uuid.uuid4()), content=gzip_json(_payload(tmp_path)))
    assert response.status_code == 404
    assert missing.status_code == 404


async def test_user_session_cannot_submit_as_agent(app: FastAPI, tmp_path: Path) -> None:
    from server_support.actors import client_for

    world = await build_project_world(app)
    async with client_for(app, world.owner) as http:
        response = await http.post(
            _url(world.project.id),  # type: ignore[union-attr]
            content=gzip_json(_payload(tmp_path)),
        )
    assert response.status_code == 403


async def test_agent_submissions_rate_limited_per_key(app: FastAPI, tmp_path: Path) -> None:
    services(app).settings.agent_submissions_per_hour = 2
    world = await build_project_world(app)
    first = await agent_token(app, world.project)  # type: ignore[arg-type]
    second = await agent_token(app, world.project)  # type: ignore[arg-type]
    payload = gzip_json(_payload(tmp_path))
    url = _url(world.project.id)  # type: ignore[union-attr]
    async with bearer(app, first) as http:
        codes = [(await http.post(url, content=payload)).status_code for _ in range(3)]
        limited = await http.post(url, content=payload)
    assert codes == [202, 202, 429]
    assert int(limited.headers["Retry-After"]) > 0
    async with bearer(app, second) as http:
        assert (await http.post(url, content=payload)).status_code == 202


async def test_agent_deeply_nested_payload_422(app: FastAPI) -> None:
    world = await build_project_world(app)
    token = await agent_token(app, world.project)  # type: ignore[arg-type]
    nested = b'{"schema_version": "1.0", "resources": ' + b"[" * 20000 + b"]" * 20000 + b"}"
    async with bearer(app, token) as http:
        response = await http.post(_url(world.project.id), content=gzip_json(nested))  # type: ignore[union-attr]
    assert response.status_code == 422
