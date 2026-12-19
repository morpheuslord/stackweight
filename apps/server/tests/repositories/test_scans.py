from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession

from stackweight_server.db.models.enums import ScanSource, ScanStatus
from stackweight_server.repositories.orgs import OrgRepository
from stackweight_server.repositories.projects import ProjectRepository
from stackweight_server.repositories.scans import (
    EvaluationRepository,
    ScanRepository,
    ScenarioRepository,
)


async def _scan(db: AsyncSession):  # type: ignore[no-untyped-def]
    org = await OrgRepository(db).add("Acme", "acme")
    project = await ProjectRepository(db).add(org.id, "Api", "api")
    scan = await ScanRepository(db).add(project.id, ScanSource.UPLOAD, created_by_user_id=None)
    return project, scan


async def test_scan_status_and_parsed_stack(db: AsyncSession) -> None:
    project, scan = await _scan(db)
    scans = ScanRepository(db)
    assert scan.status is ScanStatus.QUEUED
    await scans.set_status(scan.id, ScanStatus.FAILED, error="bad zip")
    await scans.store_parsed_stack(scan.id, {"schema_version": "1.0"}, size_bytes=24)
    await db.commit()
    await db.refresh(scan)
    assert scan.status is ScanStatus.FAILED and scan.error == "bad zip"
    assert (await scans.get_parsed_stack(scan.id)).document == {"schema_version": "1.0"}  # type: ignore[union-attr]
    assert [s.id for s in await scans.list_for_project(project.id)] == [scan.id]
    assert await scans.get(scan.id) == scan


async def test_scenarios_baseline_first(db: AsyncSession) -> None:
    _, scan = await _scan(db)
    scenarios = ScenarioRepository(db)
    other = await scenarios.add(scan.id, "Double traffic")
    base = await scenarios.add(scan.id, "Baseline", is_baseline=True)
    await db.commit()
    assert other.version == 1
    assert await scenarios.baseline_for_scan(scan.id) == base
    assert [s.name for s in await scenarios.list_for_scan(scan.id)] == [
        "Baseline",
        "Double traffic",
    ]
    assert await scenarios.get(other.id) == other


async def test_evaluation_lookup_by_hash(db: AsyncSession) -> None:
    _, scan = await _scan(db)
    scenario = await ScenarioRepository(db).add(scan.id, "Baseline", is_baseline=True)
    evaluations = EvaluationRepository(db)
    stored = await evaluations.add(
        scenario_id=scenario.id,
        input_hash="9" * 64,
        estimate={"total": "1"},
        load={},
        computed_at=datetime.now(UTC),
        duration_ms=12,
        price_snapshot_id=None,
        definition_set_version_id=None,
    )
    await db.commit()
    assert await evaluations.get_by_input_hash("9" * 64) == stored
    assert await evaluations.get_by_input_hash("8" * 64) is None
    assert await evaluations.get(stored.id) == stored
