"""Measure the server's heavy endpoints against a full database.

Usage: uv run python tools/measure_server_speed.py [--scans 3000] [snapshot.jsonl.gz ...]

Starts PostgreSQL and Redis in containers of its own (Docker is needed), stores a project with
thousands of evaluated scans, one evaluated scan of 5,000 resources and the price snapshots
given, then asks each endpoint three times and prints the quickest answer: time, processor time
of the API, database queries and size. The containers are removed at the end.
"""

from __future__ import annotations

import argparse
import asyncio
import gzip
import os
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / part / "tests") for part in ("apps/server", "packages/core")]
os.environ.setdefault("TESTCONTAINERS_RYUK_DISABLED", "true")

from cryptography.fernet import Fernet  # noqa: E402
from dramatiq.brokers.stub import StubBroker  # noqa: E402
from fastapi import FastAPI  # noqa: E402
from server_support.actors import client_for, services  # noqa: E402
from server_support.scans import stored_scan  # noqa: E402
from server_support.world import build_project_world  # noqa: E402
from sqlalchemy import event, text  # noqa: E402
from support.large import large_stack  # noqa: E402
from support.synthetic_stack import DEFINITIONS, synthetic_stack  # noqa: E402
from testcontainers.community.postgres import PostgresContainer  # noqa: E402
from testcontainers.community.redis import RedisContainer  # noqa: E402

from stackweight.models.parsed_stack import ParsedStack  # noqa: E402
from stackweight_server.db.migrate import upgrade  # noqa: E402
from stackweight_server.db.models import (  # noqa: E402
    DefinitionSet,
    DefinitionSetVersion,
    Project,
    Scan,
    ScenarioRecord,
    User,
)
from stackweight_server.db.models.enums import ScanStatus  # noqa: E402
from stackweight_server.evaluation.store import Evaluations, spec_of  # noqa: E402
from stackweight_server.main import create_app  # noqa: E402
from stackweight_server.pricing.snapshot_service import SnapshotService  # noqa: E402
from stackweight_server.repositories.projects import ProjectRepository  # noqa: E402
from stackweight_server.settings import Settings  # noqa: E402

SEARCH_STOPPED = 422
"""What a price search answers when it passes its time limit of five seconds."""
SMALL = 40
"""Resources in each of the many scans."""
COPIES = (
    "CREATE TEMP TABLE made AS SELECT n, gen_random_uuid() AS scan, gen_random_uuid() AS scenario "
    "FROM generate_series(2, :scans) AS n",
    "INSERT INTO scans (id, number, project_id, source, status, stats, created_at) "
    "SELECT made.scan, made.n, project_id, source, status, stats, "
    "now() - interval '1 hour' * made.n FROM scans, made WHERE scans.id = :scan",
    "INSERT INTO parsed_stacks (id, scan_id, document, size_bytes) "
    "SELECT gen_random_uuid(), made.scan, document, size_bytes FROM parsed_stacks, made "
    "WHERE scan_id = :scan",
    "INSERT INTO scenarios (id, scan_id, name, is_baseline, overrides, toggles, added_resources, "
    "unknown_fills, load_inputs, pricing_adjustments) SELECT made.scenario, made.scan, name, "
    "is_baseline, overrides, toggles, added_resources, unknown_fills, load_inputs, "
    "pricing_adjustments FROM scenarios, made WHERE scan_id = :scan",
    "INSERT INTO evaluations (id, scenario_id, input_hash, estimate, load, sweep, computed_at, "
    "duration_ms, snapshot_ids) SELECT gen_random_uuid(), made.scenario, "
    "md5(made.scenario::text || day), estimate, load, sweep, now() - interval '1 day' * day, "
    "duration_ms, snapshot_ids FROM evaluations, made, generate_series(1, 2) AS day "
    "WHERE scenario_id = :scenario",
)


@dataclass
class Stored:
    """Ids of what the endpoints are asked for."""

    project: uuid.UUID
    scan: uuid.UUID
    scenario: uuid.UUID
    evaluation: uuid.UUID


@dataclass
class Queries:
    """How many database queries ran."""

    count: int = 0


async def store(app: FastAPI, org: uuid.UUID, name: str, stack: ParsedStack) -> Stored:
    """Store ``stack`` as an evaluated scan of a new project."""
    made = services(app)
    async with made.sessionmaker() as db:
        project = await ProjectRepository(db).add(org, name, name)
        chosen = DefinitionSet(project_id=project.id, name="main")
        db.add(chosen)
        await db.flush()
        db.add(
            DefinitionSetVersion(set_id=chosen.id, version=1, source_yaml=DEFINITIONS, compiled={})
        )
        await db.commit()
    scan, baseline = await stored_scan(app, project, stack)
    async with made.sessionmaker() as db:
        row, scenario = await db.get(Scan, scan.id), await db.get(ScenarioRecord, baseline.id)
        if row is None or scenario is None:
            raise SystemExit("the scan was not stored")
        row.status = ScanStatus.DONE
        found = await Evaluations(db, made.evaluator).evaluate(
            row, spec_of(scenario), scenario_id=scenario.id, with_sweep=True
        )
        await db.commit()
    if found.record is None:
        raise SystemExit("the evaluation was not stored")
    return Stored(project.id, scan.id, baseline.id, found.record.id)


async def copy(app: FastAPI, one: Stored, scans: int) -> None:
    """Fill the project with copies of its scan, each evaluated on two more days."""
    async with services(app).sessionmaker() as db:
        for statement in COPIES:
            wanted = text(statement)
            given = {"scans": scans, "scan": one.scan, "scenario": one.scenario}
            await db.execute(wanted, {k: given[k] for k in wanted.compile().params})
        project = await db.get(Project, one.project)
        if project is not None:
            project.scan_count = scans
        await db.commit()
        await db.execute(text("ANALYZE"))
        await db.commit()


def endpoints(org: uuid.UUID, many: Stored, large: Stored, priced: bool) -> list[tuple[str, str]]:
    """Return what to ask for: a name and an address, or an address to post to."""
    asked = [
        ("List the scans of a project", f"/projects/{many.project}/scans"),
        ("List the projects", f"/orgs/{org}/projects"),
        ("Diagram, 5,000 resources", f"/scans/{large.scan}/graph"),
        ("Access map, 5,000 resources", f"/scans/{large.scan}/access"),
        ("Stored evaluation, 5,000 resources", f"/evaluations/{large.evaluation}"),
        (
            "Compare two scenarios, 5,000 resources",
            f"/scenarios/{large.scenario}/compare?with={large.scenario}",
        ),
        ("Diagram, 40 resources", f"/scans/{many.scan}/graph"),
        ("Stored evaluation, 40 resources", f"/evaluations/{many.evaluation}"),
    ]
    if priced:
        search = "/pricing/search?provider=aws&service=AmazonEC2"
        asked += [
            ("Price library", "/pricing/library"),
            ("Prices of a service, first page", search),
            ("Prices of a service that hold a word", f"{search}&q=m5.large"),
        ]
    return asked


def watch(app: FastAPI) -> Queries:
    """Count the database queries of the application."""
    seen = Queries()

    def after(*_: object) -> None:
        seen.count += 1

    event.listen(services(app).engine.sync_engine, "after_cursor_execute", after)
    return seen


async def measure(app: FastAPI, given: argparse.Namespace) -> None:
    """Fill the database, ask every endpoint and print a table."""
    world = await build_project_world(app)
    async with services(app).sessionmaker() as db:  # the price library is for superadmins
        owner = await db.get(User, world.owner.id)
        if owner is not None:
            owner.is_superadmin = True
        await db.commit()
    stack = synthetic_stack()
    small = stack.model_copy(update={"resources": stack.resources[:SMALL]})
    many = await store(app, world.org.id, "many", small)
    large = await store(app, world.org.id, "large", large_stack(5000))
    await copy(app, many, given.scans)
    seen = watch(app)
    lines = [
        f"{given.scans:,} scans, each evaluated three times.",
        "",
        "| Request | Time | API processor time | Queries | Size | Compressed |",
        "| --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    async with client_for(app, world.owner) as http:
        for name, address in endpoints(world.org.id, many, large, bool(given.snapshots)):
            best: tuple[float, float, int] | None = None
            for _ in range(3):
                seen.count = 0
                wall, used = time.perf_counter(), time.process_time()
                answer = await http.get(f"/api/v1{address}", timeout=None)
                took = (time.perf_counter() - wall, time.process_time() - used, seen.count)
                if answer.status_code not in (200, SEARCH_STOPPED):
                    raise SystemExit(f"{address}: {answer.status_code} {answer.text[:200]}")
                best = took if best is None else min(best, took)
            if best is None:  # pragma: no cover - the loop runs three times
                continue
            sizes = (len(answer.content), len(gzip.compress(answer.content, 5)))
            shown = " | ".join(f"{size / 1024:,.0f} KiB" for size in sizes)
            lines.append(
                f"| {name} | {best[0] * 1000:,.0f} ms | {best[1] * 1000:,.0f} ms | {best[2]} "
                f"| {shown} |"
            )
    sys.stdout.write("\n".join(lines) + "\n")


async def run(settings: Settings, given: argparse.Namespace) -> None:
    """Start the application in this process and measure it."""
    broker = StubBroker()
    broker.emit_after("process_boot")
    app = create_app(settings, broker=broker)
    async with app.router.lifespan_context(app):
        await measure(app, given)


def main() -> None:
    """Start the containers, load the prices and measure."""
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--scans", type=int, default=3000, help="scans in the project")
    parser.add_argument("snapshots", nargs="*", type=Path, help="price snapshots, one per provider")
    given = parser.parse_args()
    with (
        PostgresContainer("postgres:16-alpine", driver=None) as postgres,
        RedisContainer("redis:8-alpine") as redis,
        tempfile.TemporaryDirectory() as folder,
    ):
        url = postgres.get_connection_url()
        upgrade(url.replace("postgresql://", "postgresql+asyncpg://", 1))
        for snapshot in given.snapshots:
            SnapshotService(url).import_file(snapshot)
        settings = Settings(
            database_url=url,
            redis_url=f"redis://{redis.get_container_host_ip()}:{redis.get_exposed_port(6379)}/0",
            secret_key_encryption=Fernet.generate_key().decode(),
            public_base_url="https://sw.test",
            migrate_on_start=False,
            log_level="WARNING",
            upload_dir=Path(folder),
            eval_processes=False,
        )
        asyncio.run(run(settings, given))


if __name__ == "__main__":
    main()
