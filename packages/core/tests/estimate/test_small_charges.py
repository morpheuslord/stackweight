"""Small charges that configuration implies (pricing gap 11)."""

from __future__ import annotations

from decimal import Decimal

import pytest
from support.estimating import SimpleGraph, resource
from support.fixture_snapshot import realistic_snapshot

from stackweight.catalog import Catalog
from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.engine import EstimateEngine
from stackweight.estimate.model import LineItem
from stackweight.models.resource import Resource
from stackweight.pricing.snapshot_source import SnapshotPriceSource

GIB = 1024**3


@pytest.fixture(scope="module")
def engine(tmp_path_factory: pytest.TempPathFactory) -> EstimateEngine:
    path = realistic_snapshot(tmp_path_factory.mktemp("prices"))
    return EstimateEngine(Catalog.load_builtin(), SnapshotPriceSource.load([path]))


def _items(engine: EstimateEngine, item: Resource, usage: dict | None = None) -> list[LineItem]:
    estimate = engine.estimate(
        SimpleGraph([item]), {item.address: usage or {}}, PricingAdjustments()
    )
    return [li for li in estimate.line_items if li.address == item.address]


def test_rds_managed_master_password_is_a_secret(engine: EstimateEngine) -> None:
    db = resource(
        "aws_db_instance.db",
        attrs={"manage_master_user_password": True, "instance_class": "db.x"},
        region="ap-south-1",
    )
    secret = [li for li in _items(engine, db) if li.rule_id == "aws.rds_managed_secret"]
    assert [(li.quantity, li.monthly_usd) for li in secret] == [(Decimal(1), Decimal("0.40"))]


@pytest.mark.parametrize(
    ("period", "component", "usd"),
    [
        (300, "standard_alarm", "0.10"),
        (10, "high_resolution_alarm", "0.30"),
    ],
)
def test_alarms_cost_by_resolution(
    engine: EstimateEngine, period: int, component: str, usd: str
) -> None:
    alarm = resource("aws_cloudwatch_metric_alarm.a", attrs={"period": period}, region="ap-south-1")
    assert [(li.component_id, li.monthly_usd) for li in _items(engine, alarm)] == [
        (component, Decimal(usd))
    ]


def test_infrequent_access_log_class_ingests_at_its_own_rate(engine: EstimateEngine) -> None:
    group = resource(
        "aws_cloudwatch_log_group.g",
        attrs={"log_group_class": "INFREQUENT_ACCESS", "retention_in_days": 30},
        region="ap-south-1",
    )
    usage = {"log_bytes_ingested_per_month": 10 * GIB, "log_stored_bytes": 0.0}
    ingest = [li for li in _items(engine, group, usage) if li.component_id.startswith("ingestion")]
    assert [(li.component_id, li.monthly_usd) for li in ingest] == [
        ("ingestion_infrequent_access", Decimal("3.350"))
    ]
