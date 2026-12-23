"""Baselines priced before a snapshot arrived are evaluated again once it is active.

The prices below are made up for tests and are not real provider prices.
"""

from collections.abc import Iterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import dramatiq
import pytest
from dramatiq.brokers.stub import StubBroker
from fastapi import FastAPI
from server_support.actors import services
from server_support.scans import parsed_stack, queued, stored_scan
from server_support.world import ProjectWorld, build_project_world
from sqlalchemy import func, select

from stackweight.pricing.fetchers.base import PriceRow
from stackweight.pricing.snapshot_file import write_snapshot
from stackweight_server.db.models import EvaluationRecord, Scan, ScenarioRecord
from stackweight_server.db.models.enums import ScanStatus
from stackweight_server.jobs.broker import DEFAULT_QUEUE, REPRICE_DELAY_MS
from stackweight_server.jobs.evaluate_job import run_evaluate
from stackweight_server.jobs.pricing_job import register_pricing_actors
from stackweight_server.jobs.reprice_job import KEEP_EVALUATIONS, run_reprice
from stackweight_server.jobs.runtime import JobRuntime
from stackweight_server.pricing.pg_source import PgPriceSource
from stackweight_server.pricing.snapshot_service import SnapshotService
from stackweight_server.repositories.summaries import SummaryRepository
from stackweight_server.settings import Settings


def _row(price: str) -> PriceRow:
    return PriceRow(
        provider="aws",
        service="AmazonEC2",
        sku="SKU1",
        region="us-east-1",
        unit="Hrs",
        usd_per_unit=Decimal(price),
        term="on_demand",
        attributes={
            "productFamily": "Compute Instance",
            "instanceType": "t3.micro",
            "operatingSystem": "Linux",
            "tenancy": "Shared",
            "preInstalledSw": "NA",
            "capacitystatus": "Used",
            "licenseModel": "No License required",
        },
        effective_from=date(2026, 12, 1),
    )


class Fetcher:
    provider = "aws"

    def __init__(self, price: str) -> None:
        self.price = price

    def fetch(self, services: set[str], regions: set[str] | None) -> Iterator[PriceRow]:
        yield _row(self.price)


def _activate(settings: Settings, price: str) -> str:
    result = SnapshotService(settings.database_url_sync).refresh(
        "aws", Fetcher(price), services={"AmazonEC2"}, force=True
    )
    return str(result.snapshot_id)


def _forget_snapshot_ids(app: FastAPI) -> None:
    """The price source trusts a snapshot id for 30 s; the job's delay covers that in use."""
    prices = services(app).evaluator._prices  # type: ignore[attr-defined]
    assert isinstance(prices, PgPriceSource)
    prices.clear_cache()


@pytest.fixture
async def world(app: FastAPI) -> ProjectWorld:
    return await build_project_world(app)


async def _ingested(app: FastAPI, world: ProjectWorld, tmp: Path) -> tuple[Scan, ScenarioRecord]:
    scan, baseline = await stored_scan(app, world.project, parsed_stack(tmp))  # type: ignore[arg-type]
    await run_evaluate(JobRuntime.from_services(services(app)), baseline.id, with_sweep=True)
    return scan, baseline


async def _latest(app: FastAPI, scan: Scan) -> EvaluationRecord:
    async with services(app).sessionmaker() as db:
        return (
            await db.execute(
                select(EvaluationRecord)
                .join(ScenarioRecord, ScenarioRecord.id == EvaluationRecord.scenario_id)
                .where(ScenarioRecord.scan_id == scan.id)
                .order_by(EvaluationRecord.computed_at.desc())
                .limit(1)
            )
        ).scalar_one()


async def test_a_scan_ingested_before_prices_is_repriced(
    app: FastAPI, world: ProjectWorld, settings: Settings, tmp_path: Path
) -> None:
    scan, baseline = await _ingested(app, world, tmp_path)
    before = await _latest(app, scan)
    assert before.snapshot_ids == {"aws": "none"}
    assert before.estimate["coverage"]["counts"]["unpriced"] >= 1

    snapshot = _activate(settings, "0.0104")
    _forget_snapshot_ids(app)
    rt = JobRuntime.from_services(services(app))
    assert await run_reprice(rt, "aws") == [baseline.id]
    assert ("evaluate_scenario", (str(baseline.id), True)) in queued(app)

    await run_evaluate(rt, baseline.id, with_sweep=True)
    after = await _latest(app, scan)
    assert after.snapshot_ids == {"aws": snapshot}
    assert after.estimate["snapshot_ids"] == {"aws": snapshot}
    instance = [i for i in after.estimate["line_items"] if i["address"] == "aws_instance.api"]
    assert any(i["priced"] for i in instance)
    async with services(app).sessionmaker() as db:
        figures = await SummaryRepository(db).latest_by_scan([scan.id])
    assert Decimal(figures[scan.id].monthly_usd or "0") > 0

    # Up to date now, so nothing more is queued.
    assert await run_reprice(rt, "aws") == []


async def test_nothing_is_queued_without_an_active_snapshot(
    app: FastAPI, world: ProjectWorld, tmp_path: Path
) -> None:
    await _ingested(app, world, tmp_path)
    assert await run_reprice(JobRuntime.from_services(services(app)), "aws") == []


async def test_scans_not_done_and_other_providers_are_left_alone(
    app: FastAPI, world: ProjectWorld, settings: Settings, tmp_path: Path
) -> None:
    scan, _ = await _ingested(app, world, tmp_path)
    _activate(settings, "0.0104")
    rt = JobRuntime.from_services(services(app))
    assert await run_reprice(rt, "azure") == []
    async with services(app).sessionmaker() as db:
        stored = await db.get(Scan, scan.id)
        assert stored is not None
        stored.status = ScanStatus.EVALUATING
        await db.commit()
    assert await run_reprice(rt, "aws") == []


async def test_old_evaluations_beyond_the_kept_few_are_deleted(
    app: FastAPI, world: ProjectWorld, settings: Settings, tmp_path: Path
) -> None:
    scan, baseline = await _ingested(app, world, tmp_path)
    first = await _latest(app, scan)
    async with services(app).sessionmaker() as db:
        for n in range(KEEP_EVALUATIONS + 2):
            db.add(
                EvaluationRecord(
                    scenario_id=baseline.id,
                    input_hash=f"{n:064d}",
                    estimate=first.estimate,
                    load=first.load,
                    computed_at=first.computed_at - timedelta(days=n + 1),
                    duration_ms=1,
                )
            )
        await db.commit()
    _activate(settings, "0.0104")
    await run_reprice(JobRuntime.from_services(services(app)), "aws")
    async with services(app).sessionmaker() as db:
        count = await db.scalar(
            select(func.count())
            .select_from(EvaluationRecord)
            .where(EvaluationRecord.scenario_id == baseline.id)
        )
        kept = await db.get(EvaluationRecord, first.id)
    assert count == KEEP_EVALUATIONS
    assert kept is not None


def test_an_activated_snapshot_queues_a_delayed_reprice(settings: Settings) -> None:
    broker = StubBroker()
    actors = register_pricing_actors(broker, settings)
    settings.upload_dir.mkdir(parents=True, exist_ok=True)
    write_snapshot(
        [_row("0.0104")],
        settings.upload_dir / "aws.jsonl.gz",
        provider="aws",
        source="test",
        created_at=datetime.now(UTC),
    )
    actors["import_prices"].fn("aws.jsonl.gz", False)
    delayed = [dramatiq.Message.decode(m) for m in broker.queues[f"{DEFAULT_QUEUE}.DQ"].queue]
    assert [(m.actor_name, m.args) for m in delayed] == [("reprice_baselines", ("aws",))]
    assert delayed[0].options["eta"] >= delayed[0].message_timestamp + REPRICE_DELAY_MS
    # A refused refresh queues nothing.
    actors["refresh_prices"].fn("gcp", False)
    assert len(broker.queues[f"{DEFAULT_QUEUE}.DQ"].queue) == 1
