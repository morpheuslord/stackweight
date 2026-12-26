import uuid
from pathlib import Path

from fastapi import FastAPI
from server_support.actors import services
from server_support.scans import parsed_stack, queued, stack_zip, stored_scan, zip_bytes
from server_support.world import ProjectWorld, build_project_world
from sqlalchemy import select

from stackweight_server.db.models import (
    EvaluationRecord,
    ParsedStackRecord,
    Project,
    Scan,
    ScenarioRecord,
)
from stackweight_server.db.models.enums import ScanSource, ScanStatus
from stackweight_server.jobs.evaluate_job import run_evaluate
from stackweight_server.jobs.parse_job import NO_STACK, PARSE_FAILED, run_parse
from stackweight_server.jobs.runtime import JobRuntime, upload_path
from stackweight_server.repositories.scans import ScanRepository


async def _queued_upload(app: FastAPI, world: ProjectWorld, archive: bytes) -> uuid.UUID:
    svc = services(app)
    async with svc.sessionmaker() as db:
        scan = await ScanRepository(db).add(world.project.id, ScanSource.UPLOAD)  # type: ignore[union-attr]
        await db.commit()
    path = upload_path(svc.settings, scan.id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(archive)
    return scan.id


async def _scan(app: FastAPI, scan_id: uuid.UUID) -> Scan:
    async with services(app).sessionmaker() as db:
        scan = await db.get(Scan, scan_id)
        assert scan is not None
        return scan


async def test_parse_job_success_stores_stack_and_baseline(app: FastAPI) -> None:
    world = await build_project_world(app)
    scan_id = await _queued_upload(app, world, stack_zip())
    rt = JobRuntime.from_services(services(app))
    await run_parse(rt, scan_id)
    scan = await _scan(app, scan_id)
    assert scan.status is ScanStatus.EVALUATING
    assert scan.stack_kind == "terraform" and scan.stats["resources"] == 4
    async with services(app).sessionmaker() as db:
        baseline = (await db.execute(select(ScenarioRecord))).scalar_one()
    assert queued(app) == [("evaluate_scenario", (str(baseline.id), True))]
    assert (await rt.events.last(scan_id)).stage == "evaluating"  # type: ignore[union-attr]

    await run_evaluate(rt, baseline.id, with_sweep=True)
    assert (await _scan(app, scan_id)).status is ScanStatus.DONE
    assert (await rt.events.last(scan_id)).stage == "done"  # type: ignore[union-attr]
    async with services(app).sessionmaker() as db:
        evaluation = (await db.execute(select(EvaluationRecord))).scalar_one()
    assert evaluation.scenario_id == baseline.id
    assert "aws_instance.api" in evaluation.estimate["resource_states"]


async def test_parse_job_deletes_upload_by_default(app: FastAPI) -> None:
    world = await build_project_world(app)
    scan_id = await _queued_upload(app, world, stack_zip())
    await run_parse(JobRuntime.from_services(services(app)), scan_id)
    assert not upload_path(services(app).settings, scan_id).exists()


async def test_parse_job_keeps_upload_when_retained(app: FastAPI) -> None:
    world = await build_project_world(app)
    async with services(app).sessionmaker() as db:
        project = await db.get(Project, world.project.id)  # type: ignore[union-attr]
        assert project is not None
        project.settings = {**(project.settings or {}), "retain_uploads": True}
        await db.commit()
    scan_id = await _queued_upload(app, world, stack_zip())
    await run_parse(JobRuntime.from_services(services(app)), scan_id)
    assert upload_path(services(app).settings, scan_id).exists()


async def test_parse_job_failure_marks_failed_without_traceback_in_message(
    app: FastAPI,
) -> None:
    world = await build_project_world(app)
    empty = await _queued_upload(app, world, zip_bytes({"README.md": "nothing here"}))
    broken = await _queued_upload(app, world, b"PK\x03\x04 truncated")
    rt = JobRuntime.from_services(services(app))
    await run_parse(rt, empty)
    await run_parse(rt, broken)
    first, second = await _scan(app, empty), await _scan(app, broken)
    assert first.status is ScanStatus.FAILED and first.error == NO_STACK
    assert second.status is ScanStatus.FAILED
    assert second.error in (PARSE_FAILED, "The file is not a readable zip archive.")
    for scan in (first, second):
        assert "Traceback" not in (scan.error or "") and "File " not in (scan.error or "")
    event = await rt.events.last(empty)
    assert event is not None and event.stage == "failed" and event.message == NO_STACK
    assert not upload_path(services(app).settings, broken).exists()


async def test_a_file_with_an_escape_for_no_character_is_named_in_the_scan(app: FastAPI) -> None:
    template = 'Resources:\n  A:\n    Type: AWS::SQS::Queue\n    Properties: {QueueName: "%s"}\n'
    hcl = 'resource "aws_sqs_queue" "a" {\n  name = "x\\u0000\\uD800"\n}\n'
    files = {
        "bad.yaml": template % r"\U00110000",
        "half.yaml": template % r"\uD800",
        "main.tf": hcl,
    }
    world = await build_project_world(app)
    scan_id = await _queued_upload(app, world, zip_bytes(files))
    await run_parse(JobRuntime.from_services(services(app)), scan_id)
    assert (await _scan(app, scan_id)).status is ScanStatus.EVALUATING
    async with services(app).sessionmaker() as db:
        stack = (await db.execute(select(ParsedStackRecord))).scalar_one().document
    said = [w["message"] for w in stack["warnings"]]
    assert sorted(m.split()[0] for m in said if "escape" in m) == ["bad.yaml", "half.yaml"]
    assert all("line 4" in m for m in said if "escape" in m)
    (queue,) = stack["resources"]
    assert queue["attributes"]["name"]["value"] == "x\ufffd\ufffd"


async def test_a_map_of_ports_in_ansible_variables_is_stored(app: FastAPI) -> None:
    task = "    - amazon.aws.ec2_instance: {name: web, instance_type: t3.micro, tags: {80: a}}\n"
    files = {
        "site.yml": "- hosts: localhost\n  tasks:\n" + task,
        "group_vars/all.yml": "ports: {80: http, 443: https}\npasswords: {1: Fixture7x9Q}\n",
    }
    world = await build_project_world(app)
    scan_id = await _queued_upload(app, world, zip_bytes(files))
    await run_parse(JobRuntime.from_services(services(app)), scan_id)
    assert (await _scan(app, scan_id)).status is ScanStatus.EVALUATING
    async with services(app).sessionmaker() as db:
        stack = (await db.execute(select(ParsedStackRecord))).scalar_one().document
    (server,) = stack["resources"]
    assert server["attributes"]["tags"]["value"] == {"Name": "web", "80": "a"}
    assert "Fixture7x9Q" not in str(stack)


async def test_parse_job_skips_scan_not_queued(app: FastAPI, tmp_path: Path) -> None:
    world = await build_project_world(app)
    scan, _ = await stored_scan(app, world.project, parsed_stack(tmp_path))  # type: ignore[arg-type]
    await run_parse(JobRuntime.from_services(services(app)), scan.id)
    assert (await _scan(app, scan.id)).status is ScanStatus.EVALUATING


async def test_evaluate_job_skips_missing_scenario(app: FastAPI) -> None:
    await run_evaluate(JobRuntime.from_services(services(app)), uuid.uuid4(), with_sweep=False)
