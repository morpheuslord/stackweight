"""What log groups, buckets and keys take in, from what the stack writes there."""

from __future__ import annotations

import math
from decimal import Decimal
from functools import cache

import pytest
from support.estimating import MemoryPrices
from support.fixture_snapshot import FIXTURES
from support.matrix_checks import in_region

from stackweight.catalog import Catalog
from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.derived import LOG_COMPRESSION_RATIO, UsageContext
from stackweight.estimate.engine import EstimateEngine
from stackweight.estimate.model import Estimate, ResourceState, UsageFigure
from stackweight.estimate.usage_keys import unknown_keys
from stackweight.graph.build import build_graph
from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.registry import parse_stack
from stackweight.pricing.source import PricePoint, PriceQuery

STACK = FIXTURES / "stacks" / "watched_vpc"
CFN = "cloudformation"
DAYS = 365 / 12


class _AnyPrice(MemoryPrices):
    """Every price asked for is a dollar, as only quantities matter here."""

    def find(self, query: PriceQuery) -> list[PricePoint]:
        named = {
            "usagetype" if name.startswith("usagetype") else name: value.strip("*")
            for name, value in query.filters.items()
            if not name.endswith("not_contains")
        }
        point = PricePoint(
            sku="any",
            usd_per_unit=Decimal(1),
            unit=query.unit or "each",
            tier_start=Decimal(0),
            tier_end=None,
            attributes={"usagetype": "any", **named},
            snapshot_id="any",
        )
        return [point]


@cache
def _stack() -> ParsedStack:
    return parse_stack(STACK, in_region("eu-central-1"))


def _estimate(usage: dict[str, dict[str, float]] | None = None, month: int = 1) -> Estimate:
    catalog = Catalog.load_builtin()
    engine = EstimateEngine(catalog, _AnyPrice())
    graph = build_graph(_stack(), catalog)
    return engine.estimate(
        graph, usage or {}, PricingAdjustments(), context=UsageContext(month=month)
    )


def _figures(estimate: Estimate) -> dict[tuple[str, str], UsageFigure]:
    return {
        (line.address, figure.key): figure
        for line in estimate.line_items
        if line.worked_out is not None
        for figure in line.worked_out.figures
    }


def test_nothing_of_the_stack_is_left_without_a_price() -> None:
    found = _estimate()
    counts = found.coverage.counts
    assert (counts[ResourceState.UNPRICED], found.coverage.partly_priced) == (0, 0)
    assert found.coverage.score == 1
    before = EstimateEngine(Catalog.load_builtin(), _AnyPrice()).estimate(
        build_graph(_stack(), Catalog.load_builtin()),
        {},
        PricingAdjustments(worked_out_usage=False),
    )
    assert before.coverage.counts[ResourceState.UNPRICED] > 10
    # An endpoint has a price for its hours, and none for the bytes nobody gave.
    endpoint = 'aws_vpc_endpoint.service["kms"]'
    assert before.resource_states[endpoint] is ResourceState.PRICED
    assert before.resource_reasons[endpoint].startswith("unknown_input: ")


def test_the_range_of_the_total_reaches_as_far_as_the_worked_out_figures() -> None:
    found = _estimate()
    assert found.worked_out is not None
    assert found.range_usd is not None
    total, part = found.totals.total_usd, found.worked_out
    # Nobody gave a figure here, so nothing but the worked-out part can be off.
    assert found.range_usd == (total - part.usd + part.low_usd, total - part.usd + part.high_usd)
    assert found.range_usd[0] < total < found.range_usd[1]


def test_a_trail_pays_for_its_logs_at_the_group_and_a_function_at_itself() -> None:
    figures = _figures(_estimate())
    trail = figures[f"{CFN}.aws_cloudwatch_log_group.TrailLogs", "log_bytes_ingested_per_month"]
    assert trail.value > 0
    assert trail.low < trail.value < trail.high
    assert "aws_cloudtrail.Trail" in trail.reason
    group = f"{CFN}.aws_cloudwatch_log_group.NotifyLogs"
    assert figures[group, "log_bytes_ingested_per_month"].value == 0
    sent = figures[f"{CFN}.aws_lambda_function.Notify", "log_bytes_ingested_per_month"].value
    # Kept for 30 of the month's 30.4 days: on average half of what comes in, nearly.
    kept = 30 / DAYS
    held = sent * (kept * kept / 2 + (1 - kept) * kept) * LOG_COMPRESSION_RATIO
    assert figures[group, "log_stored_bytes"].value == pytest.approx(held)


def test_a_bucket_holds_the_logs_written_to_it_until_they_expire() -> None:
    first = _figures(_estimate())["aws_s3_bucket.logs", "stored_bytes"]
    later = _figures(_estimate(month=40))["aws_s3_bucket.logs", "stored_bytes"]
    assert later.value == pytest.approx(first.value / 0.5 * 365 / DAYS)
    assert "kept for 365 days" in first.reason


def test_access_logs_follow_the_requests_to_the_other_buckets() -> None:
    usage = {
        name: {"put_requests_per_month": 1000.0, "get_requests_per_month": 4000.0}
        for name in ("aws_s3_bucket.logs", "aws_s3_bucket.reports")
    }
    figures = _figures(_estimate(usage))
    assert figures["aws_s3_bucket.access", "stored_bytes"].value == 10_000 * 600 / 2
    assert figures["aws_s3_bucket.access", "put_requests_per_month"].value == 0


def test_a_bucket_key_saves_requests_to_the_key() -> None:
    usage = {"aws_s3_bucket.logs": {"put_requests_per_month": 5e5, "get_requests_per_month": 5e5}}
    figure = _figures(_estimate(usage))["aws_kms_key.main", "requests_per_month"]
    # A hundredth of a million, and a thousand assumed for the log group.
    assert figure.value == 11_000
    assert (figure.low, figure.high) == (10_000, 110_000)


def test_a_figure_given_for_a_log_group_is_what_counts() -> None:
    usage = {"aws_cloudwatch_log_group.flow": {"log_bytes_ingested_per_month": 5e9}}
    found = _estimate(usage)
    assert ("aws_flow_log.vpc", "log_bytes_ingested_per_month") not in _figures(found)
    lines = {(i.address, i.component_id): i.quantity for i in found.line_items}
    assert lines["aws_flow_log.vpc", "flow_log_ingestion"] == 0
    assert math.isclose(lines["aws_cloudwatch_log_group.flow", "ingestion"], 5e9 / 1024**3)


def test_protection_plans_are_counted_at_the_detector() -> None:
    figures = _figures(_estimate())
    detector = f"{CFN}.aws_guardduty_detector.Detector"
    keys = {key for address, key in figures if address == detector}
    assert {"data_events_per_month", "malware_scanned_bytes_per_month"} <= keys
    assert "audit_events_per_month" not in keys  # EKS protection is not switched on


def test_what_a_resource_writes_elsewhere_can_be_given() -> None:
    trail = f"{CFN}.aws_cloudtrail.Trail"
    usage = {trail: {"delivered_log_bytes_per_month": 8e9}}
    graph = build_graph(_stack(), Catalog.load_builtin())
    assert not list(
        unknown_keys(trail, usage[trail], graph.resources[trail], Catalog.load_builtin())
    )
    held = _figures(_estimate(usage))["aws_s3_bucket.logs", "stored_bytes"].value
    assert held > 8e9 / 2
