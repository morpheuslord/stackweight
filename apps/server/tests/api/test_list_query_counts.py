"""List endpoints read a fixed number of times, however many rows they return."""

from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from server_support.actors import Actor, client_for, make_actor, services
from server_support.scans import parsed_stack, stored_scan
from server_support.world import ProjectWorld, build_project_world
from sqlalchemy import event

from stackweight_server.db.models import ScenarioRecord
from stackweight_server.rbac.permissions import OrgRole
from stackweight_server.repositories.orgs import OrgRepository


@asynccontextmanager
async def _recording(app: FastAPI) -> AsyncIterator[list[str]]:
    engine = services(app).sessionmaker.kw["bind"]
    statements: list[str] = []

    def record(*args: object) -> None:
        statements.append(str(args[2]))

    event.listen(engine.sync_engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", record)


async def _same_count(
    app: FastAPI, actor: Actor, url: str, grow: Callable[[], Awaitable[None]], rows: int
) -> None:
    async def count() -> tuple[int, int]:
        async with client_for(app, actor) as http, _recording(app) as statements:
            listed = await http.get(url)
        assert listed.status_code == 200, listed.text
        return len(statements), len(listed.json())

    before, _ = await count()
    await grow()
    after, found = await count()
    assert found == rows
    assert after == before


async def test_orgs_list(app: FastAPI) -> None:
    world = await build_project_world(app)

    async def grow() -> None:
        async with services(app).sessionmaker() as db:
            orgs = OrgRepository(db)
            for n in range(3):
                org = await orgs.add(f"Extra {n}", f"extra-{n}")
                await orgs.add_member(org.id, world.admin.id, OrgRole.MEMBER)
            await db.commit()

    await _same_count(app, world.admin, "/api/v1/orgs", grow, 4)


async def test_members_list(app: FastAPI) -> None:
    world = await build_project_world(app)

    async def grow() -> None:
        people = [await make_actor(app, f"more{n}@example.com") for n in range(3)]
        async with services(app).sessionmaker() as db:
            for person in people:
                await OrgRepository(db).add_member(world.org.id, person.id, OrgRole.MEMBER)
            await db.commit()

    await _same_count(app, world.admin, f"/api/v1/orgs/{world.org.id}/members", grow, 9)


async def _scans(app: FastAPI, world: ProjectWorld, tmp_path: Path, n: int) -> ScenarioRecord:
    assert world.project is not None
    baseline = None
    for i in range(n):
        _, baseline = await stored_scan(app, world.project, parsed_stack(tmp_path / str(i)))
    assert baseline is not None
    return baseline


async def test_scans_and_scenarios_lists(app: FastAPI, tmp_path: Path) -> None:
    world = await build_project_world(app)
    assert world.project is not None and world.viewer is not None
    baseline = await _scans(app, world, tmp_path / "first", 1)

    async def more_scans() -> None:
        await _scans(app, world, tmp_path / "more", 3)

    scans = f"/api/v1/projects/{world.project.id}/scans"
    await _same_count(app, world.viewer, scans, more_scans, 4)

    async def more_scenarios() -> None:
        async with services(app).sessionmaker() as db:
            for n in range(3):
                db.add(ScenarioRecord(scan_id=baseline.scan_id, name=f"S{n}", is_baseline=False))
            await db.commit()

    scenarios = f"/api/v1/scans/{baseline.scan_id}/scenarios"
    await _same_count(app, world.viewer, scenarios, more_scenarios, 4)


async def test_scan_list_opens_no_estimate(app: FastAPI, tmp_path: Path) -> None:
    """Its figures come from the evaluation's own columns, never out of a whole document."""
    world = await build_project_world(app)
    assert world.project is not None and world.viewer is not None
    await _scans(app, world, tmp_path / "first", 2)
    async with client_for(app, world.viewer) as http, _recording(app) as statements:
        listed = await http.get(f"/api/v1/projects/{world.project.id}/scans")
    assert listed.status_code == 200, listed.text
    evaluations = [s for s in statements if "FROM evaluations" in s]
    assert evaluations
    for statement in evaluations:
        assert "evaluations.totals" in statement
        assert "evaluations.estimate" not in statement
        assert "evaluations.load" not in statement
