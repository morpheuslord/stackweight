import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from server_support.actors import client_for, services
from server_support.scans import parsed_stack, stored_scan
from server_support.world import build_project_world
from sqlalchemy import event

from stackweight_server.db.models import EvaluationRecord, Project, Scan, ScenarioRecord
from stackweight_server.rbac.permissions import ProjectRole, SubjectType
from stackweight_server.repositories.orgs import TeamRepository
from stackweight_server.repositories.projects import GrantRepository, GrantSpec, ProjectRepository

T0 = datetime(2026, 12, 1, tzinfo=UTC)


def _estimate(total: str, score: float) -> dict[str, Any]:
    return {
        "totals": {"total_usd": total, "by_category": {"hidden": "12.5"}},
        "range_usd": ["80.0", "140.0"],
        "coverage": {"score": score, "counts": {"unpriced": 2, "priced_with_assumptions": 3}},
    }


def _load(address: str | None, util: float | None) -> dict[str, Any]:
    bottlenecks = (
        [{"address": address, "dimension": "cpu", "util_peak": util, "rank": 1}] if address else []
    )
    return {"result": {"bottlenecks": bottlenecks}, "notes": []}


async def _evaluate(
    app: FastAPI,
    scenario_id: uuid.UUID,
    at: datetime,
    estimate: dict[str, Any],
    load: dict[str, Any],
) -> None:
    async with services(app).sessionmaker() as db:
        db.add(
            EvaluationRecord(
                scenario_id=scenario_id,
                input_hash=uuid.uuid4().hex + uuid.uuid4().hex,
                estimate=estimate,
                load=load,
                computed_at=at,
                duration_ms=5,
            )
        )
        await db.commit()


async def _scan_at(app: FastAPI, project: Project, at: datetime, tmp: Path) -> ScenarioRecord:
    scan, baseline = await stored_scan(app, project, parsed_stack(tmp))
    async with services(app).sessionmaker() as db:
        row = await db.get(Scan, scan.id)
        assert row is not None
        row.created_at = at
        await db.commit()
    return baseline


async def test_project_list_carries_latest_baseline_summary(app: FastAPI, tmp_path: Path) -> None:
    world = await build_project_world(app)
    project = world.project
    assert project is not None
    old = await _scan_at(app, project, T0, tmp_path / "a")
    new = await _scan_at(app, project, T0 + timedelta(days=1), tmp_path / "b")
    # The older scan was re-evaluated last, but the newer scan's baseline wins.
    await _evaluate(app, new.id, T0 + timedelta(days=1), _estimate("100.25", 0.9), _load("x", 0.4))
    await _evaluate(
        app, new.id, T0 + timedelta(days=2), _estimate("110.5", 0.94), _load("db", 0.97)
    )
    await _evaluate(app, old.id, T0 + timedelta(days=3), _estimate("999", 0.1), _load(None, None))
    async with services(app).sessionmaker() as db:
        other = ScenarioRecord(scan_id=new.scan_id, name="Bigger", is_baseline=False)
        db.add(other)
        await db.commit()
    await _evaluate(app, other.id, T0 + timedelta(days=4), _estimate("5000", 1.0), _load("y", 2.0))

    async with client_for(app, world.admin) as http:
        made = await http.post(
            f"/api/v1/orgs/{world.org.id}/projects", json={"name": "Empty", "slug": "empty"}
        )
        assert made.status_code == 201, made.text
        assert made.json()["baseline"] is None
        listed = await http.get(f"/api/v1/orgs/{world.org.id}/projects")
        single = await http.get(f"/api/v1/projects/{project.id}")
    assert listed.status_code == 200, listed.text
    by_slug = {p["slug"]: p for p in listed.json()}
    assert by_slug["empty"]["baseline"] is None
    summary = by_slug["api"]["baseline"]
    assert summary == {
        "scan_id": str(new.scan_id),
        "evaluated_at": "2026-12-03T00:00:00Z",
        "monthly_usd": "110.5",
        "range_low_usd": "80.0",
        "range_high_usd": "140.0",
        "hidden_usd": "12.5",
        "coverage_score": 0.94,
        "unpriced": 2,
        "assumed": 3,
        "top_bottleneck": {"address": "db", "dimension": "cpu", "util_peak": 0.97},
    }
    assert single.json()["baseline"] == summary


async def test_baseline_without_bottlenecks_or_range(app: FastAPI, tmp_path: Path) -> None:
    world = await build_project_world(app)
    assert world.project is not None
    baseline = await _scan_at(app, world.project, T0, tmp_path)
    estimate = {"totals": {"total_usd": "0", "by_category": {}}, "coverage": {"score": 1.0}}
    await _evaluate(app, baseline.id, T0, estimate, {"result": None, "notes": []})
    async with client_for(app, world.viewer) as http:
        listed = await http.get(f"/api/v1/orgs/{world.org.id}/projects")
    summary = listed.json()[0]["baseline"]
    assert summary["monthly_usd"] == "0"
    assert summary["range_low_usd"] is None and summary["hidden_usd"] is None
    assert summary["unpriced"] == 0 and summary["top_bottleneck"] is None


async def test_project_list_query_count_does_not_grow_with_projects(
    app: FastAPI, tmp_path: Path
) -> None:
    world = await build_project_world(app)
    engine = services(app).sessionmaker.kw["bind"]
    statements: list[str] = []

    def record(*args: object) -> None:
        statements.append(str(args[2]))

    url = f"/api/v1/orgs/{world.org.id}/projects"
    async with client_for(app, world.admin) as http:
        event.listen(engine.sync_engine, "before_cursor_execute", record)
        try:
            await http.get(url)
            one = len(statements)
            for n in range(4):
                created = await http.post(url, json={"name": f"P{n}", "slug": f"p{n}"})
                assert created.status_code == 201
            statements.clear()
            listed = await http.get(url)
            five = len(statements)
        finally:
            event.remove(engine.sync_engine, "before_cursor_execute", record)
    assert len(listed.json()) == 5
    assert five == one


async def test_project_list_carries_my_role_and_permissions(app: FastAPI) -> None:
    world = await build_project_world(app)
    assert world.project is not None
    url = f"/api/v1/orgs/{world.org.id}/projects"
    single = f"/api/v1/projects/{world.project.id}"
    expected = {
        "owner": "maintainer",
        "admin": "maintainer",
        "maintainer": "maintainer",
        "editor": "editor",
        "viewer": "viewer",
    }
    for name, role in expected.items():
        actor = world.actor(name)
        assert actor is not None
        async with client_for(app, actor) as http:
            listed = (await http.get(url)).json()
            one = (await http.get(single)).json()
        assert [p["my_role"] for p in listed] == [role]
        assert listed[0]["my_permissions"] == one["my_permissions"]
        assert listed[0]["my_role"] == one["my_role"] == role
        assert listed[0]["settings"] == one["settings"]
    async with client_for(app, world.viewer) as http:
        listed = (await http.get(url)).json()
    assert listed[0]["my_permissions"] == ["project.read", "scan.read"]
    assert world.member is not None
    async with client_for(app, world.member) as http:
        assert (await http.get(url)).json() == []


async def test_member_list_query_count_does_not_grow_with_projects(app: FastAPI) -> None:
    # A member sees projects through grants (direct and team), the costlier path.
    world = await build_project_world(app)
    assert world.project is not None and world.editor is not None
    engine = services(app).sessionmaker.kw["bind"]
    statements: list[str] = []

    def record(*args: object) -> None:
        statements.append(str(args[2]))

    async def count() -> tuple[int, list[dict[str, Any]]]:
        statements.clear()
        async with client_for(app, world.editor) as http:  # type: ignore[arg-type]
            event.listen(engine.sync_engine, "before_cursor_execute", record)
            try:
                listed = await http.get(url)
            finally:
                event.remove(engine.sync_engine, "before_cursor_execute", record)
        return len(statements), listed.json()

    url = f"/api/v1/orgs/{world.org.id}/projects"
    one, _ = await count()
    async with services(app).sessionmaker() as db:
        team = await TeamRepository(db).add(world.org.id, "ops")
        await TeamRepository(db).add_member(team.id, world.editor.id)
        for n in range(4):
            project = await ProjectRepository(db).add(world.org.id, f"P{n}", f"p{n}")
            subject = (
                GrantSpec(SubjectType.TEAM, team.id, ProjectRole.MAINTAINER)
                if n % 2
                else GrantSpec(SubjectType.USER, world.editor.id, ProjectRole.VIEWER)
            )
            await GrantRepository(db).replace(project.id, [subject])
        await db.commit()
    five, listed = await count()
    assert len(listed) == 5
    assert [p["my_role"] for p in listed] == [
        "editor",
        "viewer",
        "maintainer",
        "viewer",
        "maintainer",
    ]
    assert five == one
