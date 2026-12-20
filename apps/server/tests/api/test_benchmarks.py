"""Benchmarks: the library, a project's imported results layered over it, and imports."""

import json

import pytest
from fastapi import FastAPI
from server_support.actors import client_for
from server_support.world import ProjectWorld, build_project_world

PGBENCH = """\
transaction type: <builtin: TPC-B (sort of)>
scaling factor: 50
query mode: simple
number of clients: 16
number of threads: 4
duration: 60 s
number of transactions actually processed: 92418
latency average = 10.389 ms
initial connection time = 21.733 ms
tps = 1540.130021 (without initial connection time)
"""
MATCH = {"provider": "aws", "type": "aws_db_instance", "instance_class": "db.r6g.large"}


@pytest.fixture
async def world(app: FastAPI) -> ProjectWorld:
    return await build_project_world(app)


def _url(world: ProjectWorld, tail: str = "") -> str:
    assert world.project is not None
    return f"/api/v1/projects/{world.project.id}/benchmarks{tail}"


def _form(tool: str = "pgbench", match: object = MATCH) -> dict[str, str]:
    return {"tool": tool, "match": json.dumps(match), "retrieved": "2026-12-01"}


async def test_benchmark_import_pgbench(app: FastAPI, world: ProjectWorld) -> None:
    files = {"file": ("run.txt", PGBENCH.encode(), "text/plain")}
    async with client_for(app, world.editor) as http:
        first = await http.post(_url(world, "/import"), data=_form(), files=files)
        again = await http.post(_url(world, "/import"), data=_form(), files=files)
        listed = await http.get(_url(world), params={"type": "aws_db_instance"})
    assert first.status_code == 201, first.text
    entries = first.json()["entries"]
    assert {e["dimension"] for e in entries} == {"db_read_per_s", "db_write_per_s"}
    assert all(e["method"] == "user_measured" and e["match"] == MATCH for e in entries)
    assert entries[0]["capacity"] == pytest.approx(1540.130021)
    assert again.status_code == 201
    items = listed.json()
    project = [i for i in items if i["scope"] == "project"]
    assert len(project) == 2, "importing the same run twice replaces its entries"
    assert items[: len(project)] == project
    assert all(i["entry"]["match"]["type"] == "aws_db_instance" for i in items)


async def test_imported_entry_shadows_library(app: FastAPI, world: ProjectWorld) -> None:
    broad = {"provider": "aws", "type": "aws_dynamodb_table"}
    narrow = {**broad, "billing_mode": "PROVISIONED"}
    files = {"file": ("run.txt", PGBENCH.encode(), "text/plain")}
    async with client_for(app, world.editor) as http:
        await http.post(_url(world, "/import"), data=_form(match=narrow), files=files)
        before = (await http.get(_url(world), params={"type": "aws_dynamodb_table"})).json()
        await http.post(_url(world, "/import"), data=_form(match=broad), files=files)
        after = (await http.get(_url(world), params={"type": "aws_dynamodb_table"})).json()

    def flags(items: list[dict[str, object]]) -> dict[object, object]:
        return {
            i["entry"]["id"]: i["shadowed"]  # type: ignore[index]
            for i in items
            if i["scope"] == "library"
        }

    assert flags(before)["aws.dynamodb.partition_reads"] is False
    assert flags(after)["aws.dynamodb.partition_reads"] is True
    assert flags(after)["aws.dynamodb.partition_writes"] is True


async def test_benchmark_import_requires_permission(app: FastAPI, world: ProjectWorld) -> None:
    files = {"file": ("run.txt", PGBENCH.encode(), "text/plain")}
    async with client_for(app, world.viewer) as http:
        viewer = await http.post(_url(world, "/import"), data=_form(), files=files)
        read = await http.get(_url(world))
    async with client_for(app, world.other_admin) as http:
        other = await http.post(_url(world, "/import"), data=_form(), files=files)
        other_read = await http.get(_url(world))
    async with client_for(app) as http:
        anonymous = await http.get("/api/v1/benchmarks")
    assert viewer.status_code == 403
    assert read.status_code == 200
    assert other.status_code == 404 and other_read.status_code == 404
    assert anonymous.status_code == 401


@pytest.mark.parametrize(
    ("form", "body"),
    [
        (_form(match={"type": "aws_db_instance"}), PGBENCH),
        (_form(match=["not", "an", "object"]), PGBENCH),
        (_form(), "no figures here"),
        (_form(tool="k6"), "{not json"),
    ],
)
async def test_benchmark_import_unreadable_422(
    app: FastAPI, world: ProjectWorld, form: dict[str, str], body: str
) -> None:
    async with client_for(app, world.editor) as http:
        response = await http.post(
            _url(world, "/import"), data=form, files={"file": ("x", body.encode(), "text/plain")}
        )
    assert response.status_code == 422, response.text


@pytest.mark.parametrize("settings_overrides", [{"max_benchmark_import_bytes": 100}])
async def test_benchmark_import_over_limit_413(app: FastAPI, world: ProjectWorld) -> None:
    async with client_for(app, world.editor) as http:
        response = await http.post(
            _url(world, "/import"),
            data=_form(),
            files={"file": ("run.txt", PGBENCH.encode(), "text/plain")},
        )
    assert response.status_code == 413


async def test_delete_imported_entry(app: FastAPI, world: ProjectWorld) -> None:
    files = {"file": ("run.txt", PGBENCH.encode(), "text/plain")}
    async with client_for(app, world.editor) as http:
        entries = (await http.post(_url(world, "/import"), data=_form(), files=files)).json()[
            "entries"
        ]
        gone = await http.delete(_url(world, f"/{entries[0]['id']}"))
        missing = await http.delete(_url(world, f"/{entries[0]['id']}"))
        listed = await http.get(_url(world))
    assert gone.status_code == 204 and missing.status_code == 404
    assert sum(1 for i in listed.json() if i["scope"] == "project") == 1


async def test_library_filters(app: FastAPI, world: ProjectWorld) -> None:
    async with client_for(app, world.viewer) as http:
        everything = (await http.get("/api/v1/benchmarks")).json()
        cpu = (await http.get("/api/v1/benchmarks", params={"dimension": "cpu_ms_per_s"})).json()
        bad = await http.get("/api/v1/benchmarks", params={"dimension": "nope"})
    assert everything and all(e["method"] != "user_measured" for e in everything)
    assert all(e["dimension"] == "cpu_ms_per_s" for e in cpu)
    assert bad.status_code == 422
