import asyncio
import json
from pathlib import Path

from fastapi import FastAPI
from server_support.actors import client_for, services
from server_support.scans import parsed_stack, stored_scan
from server_support.world import build_project_world

from stackweight_server.db.models.enums import ScanStatus
from stackweight_server.jobs.events import ScanEvent
from stackweight_server.repositories.scans import ScanRepository


def _events(text: str) -> list[dict]:  # type: ignore[type-arg]
    return [
        json.loads(line.removeprefix("data: "))
        for line in text.splitlines()
        if line.startswith("data: ")
    ]


async def test_events_stream_replays_last_event(app: FastAPI, tmp_path: Path) -> None:
    world = await build_project_world(app)
    scan, _ = await stored_scan(app, world.project, parsed_stack(tmp_path))  # type: ignore[arg-type]
    events = services(app).events
    await events.publish(scan.id, ScanEvent(stage="evaluating", message="Estimating"))
    await events.publish(scan.id, ScanEvent(stage="done", message="Ready", progress=1.0))
    async with client_for(app, world.viewer) as http:
        response = await http.get(f"/api/v1/scans/{scan.id}/events")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    received = _events(response.text)
    assert [e["stage"] for e in received] == ["done"]
    assert "event: done" in response.text


async def test_events_for_finished_scan_without_stored_event(app: FastAPI, tmp_path: Path) -> None:
    world = await build_project_world(app)
    scan, _ = await stored_scan(app, world.project, parsed_stack(tmp_path))  # type: ignore[arg-type]
    async with services(app).sessionmaker() as db:
        await ScanRepository(db).set_status(scan.id, ScanStatus.FAILED, error="It broke.")
        await db.commit()
    async with client_for(app, world.viewer) as http:
        response = await http.get(f"/api/v1/scans/{scan.id}/events")
    assert _events(response.text) == [
        {**_events(response.text)[0], "stage": "failed", "message": "It broke."}
    ]


async def test_subscribe_yields_replay_then_new_events(app: FastAPI, tmp_path: Path) -> None:
    world = await build_project_world(app)
    scan, _ = await stored_scan(app, world.project, parsed_stack(tmp_path))  # type: ignore[arg-type]
    events = services(app).events
    await events.publish(scan.id, ScanEvent(stage="parsing", message="Parsing"))
    seen: list[str] = []

    async def consume() -> None:
        async for event in events.subscribe(scan.id):
            seen.append(event.stage)

    task = asyncio.create_task(consume())
    while not seen:
        await asyncio.sleep(0.01)
    await events.publish(scan.id, ScanEvent(stage="evaluating", message="Estimating"))
    await events.publish(scan.id, ScanEvent(stage="done", message="Ready"))
    await asyncio.wait_for(task, timeout=5)
    assert seen == ["parsing", "evaluating", "done"]


async def test_events_permissions(app: FastAPI, tmp_path: Path) -> None:
    world = await build_project_world(app)
    scan, _ = await stored_scan(app, world.project, parsed_stack(tmp_path))  # type: ignore[arg-type]
    async with client_for(app) as http:
        assert (await http.get(f"/api/v1/scans/{scan.id}/events")).status_code == 401
    async with client_for(app, world.other_admin) as http:
        assert (await http.get(f"/api/v1/scans/{scan.id}/events")).status_code == 404


async def test_subscription_ends_after_max_seconds(app: FastAPI, tmp_path: Path) -> None:
    world = await build_project_world(app)
    scan, _ = await stored_scan(app, world.project, parsed_stack(tmp_path))  # type: ignore[arg-type]
    events = services(app).events
    await events.publish(scan.id, ScanEvent(stage="parsing", message="Parsing"))
    seen = [e.stage async for e in events.subscribe(scan.id, max_seconds=0.2)]
    assert seen == ["parsing"]
