"""Data lake and stream services, priced from live ap-south-1 rows and checked by hand.

AWS counts a GB as 2^30 bytes and a TB as 2^40.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path

import pytest
from support.platform_prices import catalog, price_source

from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.engine import EstimateEngine
from stackweight.graph.build import build_graph
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.pricing.fetchers import PriceRow

FIXTURES = Path(__file__).parents[1] / "fixtures"
ROWS = FIXTURES / "pricing" / "snapshots" / "aws_data_lake.rows.jsonl"
GIB = 1024.0**3
STREAM = {"messages_per_month": 100e6, "received_bytes_per_month": 100 * GIB}

USAGE: dict[str, dict[str, float]] = {
    "aws_athena_workgroup.w": {"scanned_bytes_per_month": 2 * 1024.0**4},
    "aws_glue_job.etl": {"invocations_per_month": 30, "avg_duration_ms": 1_200_000},
    "aws_glue_job.flex": {"invocations_per_month": 30, "avg_duration_ms": 3_600_000},
    "aws_glue_crawler.c": {"dpu_hours_per_month": 10},
    "aws_redshift_cluster.dw": {"stored_bytes": 100 * GIB},
    "aws_redshiftserverless_namespace.n": {"stored_bytes": 100 * GIB},
    "aws_redshiftserverless_workgroup.s": {"busy_hours_per_month": 50},
    "aws_kinesis_stream.p": STREAM,
    "aws_kinesis_stream.od": {**STREAM, "sent_bytes_per_month": 200 * GIB},
    "aws_kinesis_firehose_delivery_stream.f": STREAM,
    "aws_kinesis_firehose_delivery_stream.k": STREAM,
    "aws_emrserverless_application.e": {
        "vcpu_hours_per_month": 100,
        "memory_gb_hours_per_month": 400,
    },
}

EXPECTED = {
    ("aws_athena_workgroup.w", "data_scanned"): "10.00",  # 2 TB at 5
    ("aws_athena_capacity_reservation.r", "reserved_capacity"): "4905.60",  # 24 x 730 x 0.28
    ("aws_glue_job.etl", "job_runs"): "44.00",  # 30 x 1/3 h x 5 x 2 DPU = 100 at 0.44
    ("aws_glue_job.flex", "job_runs"): "60.90",  # 30 h x 10 DPU at the Glue 6.0 flex 0.203
    ("aws_glue_crawler.c", "crawler_runs"): "4.40",
    ("aws_redshift_cluster.dw", "node_hours"): "1803.10",  # 2 x 730 x 1.235
    ("aws_redshift_cluster.dw", "managed_storage"): "2.61",
    ("aws_redshift_cluster.old", "node_hours"): "229.95",  # dense compute includes its storage
    ("aws_redshiftserverless_namespace.n", "managed_storage"): "2.61",
    ("aws_redshiftserverless_workgroup.s", "rpu_hours"): "684.00",  # 50 h x 32 at 0.4275
    ("aws_kinesis_stream.p", "shard_hours"): "51.10",  # 4 x 730 x 0.0175
    ("aws_kinesis_stream.p", "payload_units"): "1.85",  # each record is under 25 KB
    ("aws_kinesis_stream.od", "stream_hours"): "37.74",
    ("aws_kinesis_stream.od", "data_in"): "19.51",  # 1,074 bytes are 2 KB
    ("aws_kinesis_stream.od", "data_out"): "10.34",
    # 100 million records of about 1 KB are billed as 5 KB each: 476.84 GB at 0.034
    ("aws_kinesis_firehose_delivery_stream.f", "data_ingested"): "16.21",
    ("aws_kinesis_firehose_delivery_stream.f", "format_conversion"): "2.10",
    # Read from a stream, there is no rounding: 100 GB at 0.034
    ("aws_kinesis_firehose_delivery_stream.k", "data_ingested"): "3.40",
    ("aws_emrserverless_application.e", "vcpu_hours"): "4.43",  # Arm: 0.044265
    ("aws_emrserverless_application.e", "memory_hours"): "1.93",
}


@pytest.fixture(scope="module")
def items(tmp_path_factory: pytest.TempPathFactory) -> dict[tuple[str, str], Decimal | None]:
    rows = [PriceRow.model_validate(json.loads(x)) for x in ROWS.read_text("utf-8").splitlines()]
    stack = parse_stack(FIXTURES / "stacks" / "terraform" / "data_lake", ParseOptions())
    engine = EstimateEngine(catalog(), price_source(tmp_path_factory.mktemp("prices"), rows))
    estimate = engine.estimate(build_graph(stack, catalog()), USAGE, PricingAdjustments())
    return {(i.address, i.component_id): i.monthly_usd for i in estimate.line_items}


@pytest.mark.parametrize(
    ("key", "usd"), [pytest.param(k, v, id=".".join(k)) for k, v in EXPECTED.items()]
)
def test_each_charge_matches_the_hand_calculation(
    items: dict[tuple[str, str], Decimal | None], key: tuple[str, str], usd: str
) -> None:
    found = items[key]
    assert found is not None
    assert round(found, 2) == Decimal(usd)


def test_nothing_else_is_charged(items: dict[tuple[str, str], Decimal | None]) -> None:
    assert items.keys() == EXPECTED.keys()
