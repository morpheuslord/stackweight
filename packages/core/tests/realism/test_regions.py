"""The same stack in fourteen AWS regions: every charge has a price, and it is the right one.

The bill of each region is in ``cases/aws_regions.csv``. It was worked out from AWS's own price
files by the exact name of each usage type and the quantities below, by a script that shares no
code with the engine. Three regions stand for the traps: AWS spells a usage type its own way in
Singapore and Ireland, and files load balancers in another price list in the newer regions.
"""

from __future__ import annotations

import csv
import json
from datetime import UTC, date, datetime
from decimal import Decimal
from functools import cache
from typing import Any, Final

import pytest
from support.realism import REALISM, estimate

from stackweight.estimate.account import FREE_ALLOWANCE_ID
from stackweight.estimate.model import Estimate, Flow
from stackweight.pricing.fetchers.base import PriceRow
from stackweight.pricing.snapshot_file import SnapshotHeader
from stackweight.pricing.snapshot_source import SnapshotPriceSource

GIB: Final = 1024**3
MILLION: Final = 1_000_000

STACK: Final[dict[str, dict[str, Any]]] = {
    "aws_instance.web": {
        "instance_type": "t3.medium",
        "root_block_device": [{"volume_type": "gp3", "volume_size": 30}],
        "operating_system": "Linux",
        "tenancy": "default",
        "associate_public_ip_address": True,
    },
    "aws_db_instance.main": {
        "engine": "postgres",
        "engine_version": "17.2",
        "instance_class": "db.t3.medium",
        "allocated_storage": 100,
        "storage_type": "gp2",
        "multi_az": True,
        "backup_retention_period": 0,
        "manage_master_user_password": True,
    },
    "aws_elasticache_cluster.cache": {
        "engine": "redis",
        "engine_version": "7.1",
        "node_type": "cache.t3.medium",
        "num_cache_nodes": 1,
    },
    "aws_lb.main": {"load_balancer_type": "application", "internal": True},
    "aws_lb.tcp": {"load_balancer_type": "network", "internal": True},
    "aws_elb.old": {"internal": True},
    "aws_nat_gateway.a": {},
    "aws_eip.a": {},
    "aws_s3_bucket.data": {},
    "aws_dynamodb_table.items": {"billing_mode": "PAY_PER_REQUEST"},
    "aws_lambda_function.fn": {"memory_size": 1024, "architectures": ["x86_64"]},
    "aws_sqs_queue.q": {},
    "aws_sns_topic.t": {},
    "aws_kms_key.k": {},
    "aws_secretsmanager_secret.s": {},
    "aws_cloudwatch_log_group.l": {"retention_in_days": 30},
    "aws_cloudwatch_metric_alarm.a": {"period": 300},
    "aws_ecr_repository.r": {},
    "aws_efs_file_system.f": {},
    "aws_ecs_service.svc": {
        "launch_type": "FARGATE",
        "desired_count": 2,
        "cpu": "512",
        "memory": "1024",
    },
    "aws_eks_cluster.k": {"version": "1.36"},
    "aws_apigatewayv2_api.h": {"protocol_type": "HTTP"},
    "aws_api_gateway_rest_api.r": {},
    "aws_kinesis_stream.k": {"shard_count": 2},
    "aws_wafv2_web_acl.w": {"scope": "REGIONAL"},
    "aws_ec2_transit_gateway_vpc_attachment.t": {},
    "aws_ebs_volume.v": {"type": "gp3", "size": 200, "iops": 3000, "throughput": 125},
    "aws_opensearch_domain.o": {
        "engine_version": "OpenSearch_2.17",
        "cluster_config": [{"instance_type": "t3.small.search", "instance_count": 2}],
        "ebs_options": [{"ebs_enabled": True, "volume_type": "gp3", "volume_size": 50}],
    },
}
USAGE: Final[dict[str, dict[str, float]]] = {
    "aws_ecs_service.svc": {"task_vcpu": 0.5, "task_memory_gib": 1},
    "aws_lb.main": {
        "requests_per_month": 0,
        "new_connections_per_s": 0,
        "rule_evaluations_per_s": 0,
        "active_connections": 0,
        "bytes_processed_per_month": 7300 * GIB,
        "lcu_hours_per_month": 7300,
    },
    "aws_lb.tcp": {
        "new_connections_per_s": 0,
        "active_connections": 0,
        "bytes_processed_per_month": 1460 * GIB,
        "lcu_hours_per_month": 1460,
    },
    "aws_elb.old": {"bytes_processed_per_month": 100 * GIB},
    "aws_nat_gateway.a": {"other_bytes_processed_per_month": 100 * GIB},
    "aws_s3_bucket.data": {
        "stored_bytes": 1000 * GIB,
        "put_requests_per_month": MILLION,
        "get_requests_per_month": 10 * MILLION,
    },
    "aws_dynamodb_table.items": {
        "read_request_units_per_month": 100 * MILLION,
        "write_request_units_per_month": 10 * MILLION,
        "stored_bytes": 100 * GIB,
    },
    "aws_lambda_function.fn": {
        "invocations_per_month": 10 * MILLION,
        "avg_duration_ms": 100,
        "log_bytes_ingested_per_month": 0,
    },
    "aws_sqs_queue.q": {"requests_per_month": 10 * MILLION},
    "aws_sns_topic.t": {"publishes_per_month": 10 * MILLION},
    "aws_kms_key.k": {"requests_per_month": MILLION},
    "aws_secretsmanager_secret.s": {"api_calls_per_month": 100_000},
    "aws_cloudwatch_log_group.l": {
        "log_bytes_ingested_per_month": 100 * GIB,
        "log_stored_bytes": 100 * GIB,
    },
    "aws_ecr_repository.r": {"stored_bytes": 50 * GIB},
    "aws_efs_file_system.f": {"stored_bytes": 100 * GIB},
    "aws_apigatewayv2_api.h": {"requests_per_month": 10 * MILLION},
    "aws_api_gateway_rest_api.r": {"requests_per_month": 10 * MILLION},
    "aws_kinesis_stream.k": {
        "messages_per_month": 100 * MILLION,
        "received_bytes_per_month": 100 * MILLION * 1024,
    },
    "aws_wafv2_web_acl.w": {"requests_per_month": 10 * MILLION},
    "aws_ec2_transit_gateway_vpc_attachment.t": {"bytes_processed_per_month": 100 * GIB},
}
EGRESS: Final = Flow(source="aws_instance.web", target="internet", bytes_per_month=500 * GIB)


@cache
def _bills() -> dict[str, dict[str, Decimal]]:
    """Read the bill of each region: dollars by resource and component."""
    text = (REALISM / "cases" / "aws_regions.csv").read_text(encoding="utf-8").splitlines()
    out: dict[str, dict[str, Decimal]] = {}
    for row in csv.DictReader(text):
        line = row.pop("line")
        for region, dollars in row.items():
            out.setdefault(region, {})[line] = Decimal(dollars)
    return out


@cache
def _prices() -> SnapshotPriceSource:
    text = (REALISM / "prices" / "aws_regions.jsonl").read_text(encoding="utf-8").splitlines()
    day = date.fromisoformat(json.loads(text[0])["read"])
    same = {"provider": "aws", "term": "on_demand", "effective_from": day}
    rows = [PriceRow.model_validate({**same, **json.loads(line)}) for line in text[1:]]
    header = SnapshotHeader(
        provider="aws",
        source="realism",
        created_at=datetime(2026, 12, 25, tzinfo=UTC),
        row_count=len(rows),
        sha256_of_rows="0" * 64,
    )
    return SnapshotPriceSource({"aws": header}, rows)


def _estimate(region: str) -> Estimate:
    return estimate(STACK, USAGE, region=region, flows=[EGRESS], source=_prices())


def test_the_regions_cover_every_continent() -> None:
    assert len(_bills()) == 14
    places = {region.split("-")[0] for region in _bills()}
    assert places == {"us", "ca", "mx", "sa", "eu", "ap", "me", "af"}


@pytest.mark.parametrize("region", sorted(_bills()))
def test_every_charge_costs_what_the_regions_price_list_says(region: str) -> None:
    items = _estimate(region).line_items
    assert [f"{i.address} {i.component_id}: {i.reason}" for i in items if not i.priced] == []
    got = {
        f"{i.address} {i.component_id}": i.monthly_usd
        for i in items
        if i.monthly_usd and i.component_id != FREE_ALLOWANCE_ID
    }
    assert got.keys() == _bills()[region].keys()
    wrong = {
        line: (got[line], wanted)
        for line, wanted in _bills()[region].items()
        if abs((got[line] or 0) - wanted) > Decimal("0.000001")
    }
    assert wrong == {}


def test_govcloud_has_fewer_free_allowances() -> None:
    def free(region: str) -> set[str | None]:
        items = _estimate(region).line_items
        return {i.rule_id for i in items if i.component_id == FREE_ALLOWANCE_ID}

    assert free("us-east-1") - free("us-gov-west-1") == {
        "aws.free.dynamodb_storage",
        "aws.free.internet_egress",
        "aws.free.sns_requests",
    }


@pytest.mark.parametrize(
    ("region", "stack"),
    [
        ("cn-north-1", {"aws_eip.a": {}}),
        ("chinaeast2", {"azurerm_public_ip.a": {"sku": "Standard", "allocation_method": "Static"}}),
    ],
)
def test_chinas_regions_say_why_they_have_no_price(
    region: str, stack: dict[str, dict[str, Any]]
) -> None:
    items = estimate(stack, region=region).line_items
    assert items
    for item in items:
        assert not item.priced
        assert "separate company in China" in (item.reason or "")
