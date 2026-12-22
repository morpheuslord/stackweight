"""Suggesting a bigger instance class through the API.

The ``app`` fixture uses the default evaluator, so suggestions run in the process pool. The
prices below are made up for tests and are not real provider prices.
"""

import uuid
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi import FastAPI
from server_support.actors import client_for, services
from server_support.scans import parsed_stack, stored_scan
from server_support.world import ProjectWorld, build_project_world

from stackweight.benchmarks.model import BenchmarkEntry, SourceRef
from stackweight.load.operations import Dimension
from stackweight.pricing.fetchers.base import PriceRow
from stackweight_server.db.models import Project, Scan, ScenarioRecord
from stackweight_server.db.models.enums import BenchmarkScope
from stackweight_server.evaluation.inputs import entry_columns
from stackweight_server.pricing.snapshot_service import SnapshotService
from stackweight_server.repositories.load import BenchmarkRepository, DefinitionRepository
from stackweight_server.settings import Settings

DEFINITIONS = """\
version: 1
drivers:
  users: {kind: count, value: 100}
  calls_per_user: {kind: rate, value: 1, per: users, every: second}
actions:
  call_api:
    rate: "drivers.calls_per_user * drivers.users"
    ops: {api_request: 1}
relations:
  - op: api_request
    to: "aws_instance.api"
"""
COMPUTE = {
    "productFamily": "Compute Instance",
    "operatingSystem": "Linux",
    "tenancy": "Shared",
    "preInstalledSw": "NA",
    "capacitystatus": "Used",
    "licenseModel": "No License required",
}
HOURLY = {"m5.large": "0.1", "m5.xlarge": "0.2", "c6g.2xlarge": "0.3"}
ON_M5 = {"overrides": {"aws_instance.api": {"instance_type": "m5.large"}}}


class Fetcher:
    provider = "aws"

    def fetch(self, services: set[str], regions: set[str] | None) -> Iterator[PriceRow]:
        for i, (name, price) in enumerate(HOURLY.items()):
            yield PriceRow(
                provider="aws",
                service="AmazonEC2",
                sku=f"SKU{i}",
                region="us-east-1",
                unit="Hrs",
                usd_per_unit=Decimal(price),
                term="on_demand",
                attributes={**COMPUTE, "instanceType": name},
                effective_from=date(2026, 12, 1),
            )


def _entry(instance_type: str, capacity: float) -> BenchmarkEntry:
    return BenchmarkEntry(
        id=f"user.k6.{instance_type}",
        match={"provider": "aws", "type": "aws_instance", "instance_type": instance_type},
        dimension=Dimension.API_REQUEST_PER_S,
        capacity=capacity,
        unit="ops/s",
        method="user_measured",
        source=SourceRef(title="k6 run on 2026-12-01", retrieved=date(2026, 12, 1)),
    )


@pytest.fixture
async def world(app: FastAPI) -> ProjectWorld:
    return await build_project_world(app)


@pytest.fixture
async def scan(app: FastAPI, world: ProjectWorld, tmp_path: Path) -> tuple[Scan, ScenarioRecord]:
    return await stored_scan(app, world.project, parsed_stack(tmp_path))  # type: ignore[arg-type]


@pytest.fixture
def prices(settings: Settings) -> None:
    SnapshotService(settings.database_url_sync).refresh(
        "aws", Fetcher(), services={"AmazonEC2"}, force=True
    )


async def _load_setup(app: FastAPI, project: Project) -> None:
    async with services(app).sessionmaker() as db:
        dset = await DefinitionRepository(db).add_set(project.id, "main")
        await DefinitionRepository(db).add_version(dset.id, DEFINITIONS, {}, created_by=None)
        for entry in (_entry("m5.large", 80.0), _entry("c6g.2xlarge", 400.0)):
            await BenchmarkRepository(db).add(
                scope=BenchmarkScope.PROJECT, project_id=project.id, **entry_columns(entry)
            )
        await db.commit()


async def test_suggests_the_class_that_fits(
    app: FastAPI, world: ProjectWorld, scan: tuple[Scan, ScenarioRecord], prices: None
) -> None:
    assert world.project is not None
    await _load_setup(app, world.project)
    body = {"address": "aws_instance.api", "scenario": ON_M5}
    async with client_for(app, world.viewer) as http:
        response = await http.post(f"/api/v1/scans/{scan[0].id}/class-suggestion", json=body)
    assert response.status_code == 200, response.text
    out = response.json()
    assert out["attribute"] == "instance_type" and out["current_class"] == "m5.large"
    assert out["dimension"] == "api_request_per_s"
    assert out["current_util_peak"] == pytest.approx(100 / 80)
    assert Decimal(out["current_monthly_usd"]) == Decimal("73.0")
    suggested = out["suggested"]
    assert suggested["instance_class"] == "c6g.2xlarge"
    assert suggested["util_peak"] == pytest.approx(0.25)
    assert suggested["band"] == "low" and suggested["meets_target"] is True
    assert Decimal(suggested["monthly_usd"]) == Decimal("219.0")
    assert Decimal(suggested["delta_usd"]) == Decimal("146.0")
    assert suggested["benchmark_id"] == "user.k6.c6g.2xlarge"
    options = {o["instance_class"]: o for o in out["options"]}
    assert set(options) == {"c6g.2xlarge", "m5.xlarge"}
    xlarge = options["m5.xlarge"]
    assert xlarge["capacity"] is None and xlarge["util_peak"] is None
    assert xlarge["band"] == "not_assessable"
    assert Decimal(xlarge["monthly_usd"]) == Decimal("146.0")
    assert out["reason"] is None


async def test_unpriced_classes_have_no_cost(
    app: FastAPI, world: ProjectWorld, scan: tuple[Scan, ScenarioRecord]
) -> None:
    assert world.project is not None
    await _load_setup(app, world.project)
    body = {"address": "aws_instance.api", "scenario": ON_M5}
    async with client_for(app, world.viewer) as http:
        response = await http.post(f"/api/v1/scans/{scan[0].id}/class-suggestion", json=body)
    assert response.status_code == 200, response.text
    out = response.json()
    assert out["current_monthly_usd"] is None
    suggested = out["suggested"]
    assert suggested["instance_class"] == "c6g.2xlarge"
    assert suggested["monthly_usd"] is None and suggested["delta_usd"] is None
    assert suggested["reason"].startswith("price unknown")


async def test_without_definitions_says_why(
    app: FastAPI, world: ProjectWorld, scan: tuple[Scan, ScenarioRecord]
) -> None:
    async with client_for(app, world.viewer) as http:
        response = await http.post(
            f"/api/v1/scans/{scan[0].id}/class-suggestion", json={"address": "aws_instance.api"}
        )
    assert response.status_code == 200, response.text
    out = response.json()
    assert out["suggested"] is None and out["options"] == []
    assert "no load definitions" in out["reason"]


async def test_unknown_address_conflicts(
    app: FastAPI, world: ProjectWorld, scan: tuple[Scan, ScenarioRecord]
) -> None:
    assert world.project is not None
    await _load_setup(app, world.project)
    async with client_for(app, world.viewer) as http:
        response = await http.post(
            f"/api/v1/scans/{scan[0].id}/class-suggestion", json={"address": "aws_instance.gone"}
        )
    assert response.status_code == 409, response.text
    assert "aws_instance.gone" in response.json()["detail"]


async def test_target_is_bounded_and_scan_is_checked(
    app: FastAPI, world: ProjectWorld, scan: tuple[Scan, ScenarioRecord]
) -> None:
    async with client_for(app, world.viewer) as http:
        bad = await http.post(
            f"/api/v1/scans/{scan[0].id}/class-suggestion",
            json={"address": "aws_instance.api", "target": 1.5},
        )
        missing = await http.post(
            f"/api/v1/scans/{uuid.uuid4()}/class-suggestion", json={"address": "aws_instance.api"}
        )
    assert bad.status_code == 422
    assert missing.status_code == 404
