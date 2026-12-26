"""The same stack in fourteen AWS and ten Azure regions: every charge has the right price.

The bill of each region is in ``cases/aws_regions.csv`` and ``cases/azure_regions.csv``. It was
worked out from the provider's own price list by the exact name of each usage type or meter and
the quantities below, by a script that shares no code with the engine. Some regions stand for
traps: AWS spells a usage type its own way in Singapore and Ireland, and files load balancers in
another price list in its newer regions.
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
AZURE_STACK: Final[dict[str, dict[str, Any]]] = {
    "azurerm_linux_virtual_machine.web": {
        "size": "Standard_D2s_v5",
        "os_disk": [
            {"storage_account_type": "Premium_LRS", "disk_size_gb": 128, "caching": "ReadWrite"}
        ],
    },
    "azurerm_windows_virtual_machine.win": {
        "size": "Standard_D2s_v5",
        "os_disk": [
            {"storage_account_type": "StandardSSD_LRS", "disk_size_gb": 128, "caching": "None"}
        ],
    },
    "azurerm_public_ip.a": {"sku": "Standard", "allocation_method": "Static"},
    "azurerm_nat_gateway.n": {"sku_name": "Standard"},
    "azurerm_storage_account.s": {
        "account_tier": "Standard",
        "account_replication_type": "LRS",
        "account_kind": "StorageV2",
        "access_tier": "Hot",
    },
    "azurerm_mssql_database.d": {"sku_name": "GP_Gen5_2", "max_size_gb": 32},
    "azurerm_mssql_database.s0": {"sku_name": "S0", "max_size_gb": 250},
    "azurerm_postgresql_flexible_server.p": {
        "sku_name": "GP_Standard_D2ds_v5",
        "storage_mb": 131072,
        "version": "16",
    },
    "azurerm_service_plan.f": {"os_type": "Linux", "sku_name": "P1v3", "worker_count": 1},
    "azurerm_redis_cache.r": {"sku_name": "Standard", "family": "C", "capacity": 1},
    "azurerm_eventhub_namespace.e": {"sku": "Standard", "capacity": 1},
    "azurerm_key_vault.k": {"sku_name": "standard"},
    "azurerm_cosmosdb_sql_database.c": {"throughput": 400, "account_name": "a"},
    "azurerm_dns_zone.z": {},
    "azurerm_application_gateway.g": {
        "sku": [{"name": "Standard_v2", "tier": "Standard_v2", "capacity": 2}]
    },
    "azurerm_kubernetes_cluster.k": {
        "sku_tier": "Standard",
        "default_node_pool": [
            {"vm_size": "Standard_D2s_v5", "node_count": 2, "os_disk_size_gb": 128}
        ],
    },
    "azurerm_lb.b": {"sku": "Standard", "load_balancing_rules": [{"name": "web"}]},
}
AZURE_USAGE: Final[dict[str, dict[str, float]]] = {
    "azurerm_nat_gateway.n": {"bytes_processed_per_month": 100 * GIB},
    "azurerm_storage_account.s": {
        "stored_bytes": 1000 * GIB,
        "read_operations_per_month": MILLION,
        "write_operations_per_month": MILLION,
    },
    "azurerm_eventhub_namespace.e": {"messages_per_month": 100 * MILLION},
    "azurerm_key_vault.k": {"operations_per_month": MILLION},
    "azurerm_dns_zone.z": {"queries_per_month": 10 * MILLION},
    "azurerm_lb.b": {"bytes_processed_per_month": 100 * GIB},
}


@cache
def _bills(provider: str) -> dict[str, dict[str, Decimal]]:
    """Read the bill of each region: dollars by resource and component."""
    text = (REALISM / "cases" / f"{provider}_regions.csv").read_text(encoding="utf-8")
    out: dict[str, dict[str, Decimal]] = {}
    for row in csv.DictReader(text.splitlines()):
        line = row.pop("line")
        for region, dollars in row.items():
            out.setdefault(region, {})[line] = Decimal(dollars)
    return out


@cache
def _prices(provider: str) -> SnapshotPriceSource:
    path = REALISM / "prices" / f"{provider}_regions.jsonl"
    text = path.read_text(encoding="utf-8").splitlines()
    day = date.fromisoformat(json.loads(text[0])["read"])
    same = {"provider": provider, "term": "on_demand", "effective_from": day}
    rows = [PriceRow.model_validate({**same, **json.loads(line)}) for line in text[1:]]
    header = SnapshotHeader(
        provider=provider,
        source="realism",
        created_at=datetime(2026, 12, 25, tzinfo=UTC),
        row_count=len(rows),
        sha256_of_rows="0" * 64,
    )
    return SnapshotPriceSource({provider: header}, rows)


def _estimate(provider: str, region: str) -> Estimate:
    aws = provider == "aws"
    server = "aws_instance.web" if aws else "azurerm_linux_virtual_machine.web"
    out = Flow(source=server, target="internet", bytes_per_month=500 * GIB)
    stack, usage = (STACK, USAGE) if aws else (AZURE_STACK, AZURE_USAGE)
    return estimate(stack, usage, region=region, flows=[out], source=_prices(provider))


def test_the_regions_cover_every_continent() -> None:
    assert (len(_bills("aws")), len(_bills("azure"))) == (14, 10)
    places = {region.split("-")[0] for region in _bills("aws")}
    assert places == {"us", "ca", "mx", "sa", "eu", "ap", "me", "af"}


@pytest.mark.parametrize(
    ("provider", "region"),
    [(provider, region) for provider in ("aws", "azure") for region in _bills(provider)],
)
def test_every_charge_costs_what_the_regions_price_list_says(provider: str, region: str) -> None:
    items = _estimate(provider, region).line_items
    assert [f"{i.address} {i.component_id}: {i.reason}" for i in items if not i.priced] == []
    got = {
        f"{i.address} {i.component_id}": i.monthly_usd
        for i in items
        if i.monthly_usd and i.component_id != FREE_ALLOWANCE_ID
    }
    assert got.keys() == _bills(provider)[region].keys()
    wrong = {
        line: (got[line], wanted)
        for line, wanted in _bills(provider)[region].items()
        if abs((got[line] or 0) - wanted) > Decimal("0.000001")
    }
    assert wrong == {}


def test_govcloud_has_fewer_free_allowances() -> None:
    def free(region: str) -> set[str | None]:
        items = _estimate("aws", region).line_items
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
