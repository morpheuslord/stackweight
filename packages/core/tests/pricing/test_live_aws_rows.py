"""Catalog lookups against real rows of the live AWS offer files.

``aws_live_rows.jsonl`` copies on-demand rows from the ap-south-1 and us-east-1 offer files
(2026-12-23), including the look-alike rows that once matched instead of the standard one:
ElastiCache extended support node hours, regional NAT gateway hours and bytes, S3 annotation
requests and RDS backup storage of other engines. Each lookup must match exactly one SKU, so a
filter that lets a second distinct price through fails here instead of picking by SKU order.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from stackweight.catalog import Catalog
from stackweight.catalog.filters import render_filters
from stackweight.pricing.matcher import filters_match, select_price
from stackweight.pricing.selector import PriceSelector
from stackweight.pricing.source import PricePoint

ROWS = Path(__file__).parents[1] / "fixtures" / "pricing" / "snapshots" / "aws_live_rows.jsonl"

REDIS = {"engine": "redis", "node_type": "cache.t3.micro", "num_cache_nodes": 1}
VALKEY = {"engine": "valkey", "node_type": "cache.t3.micro", "num_cache_nodes": 1}
MSK = {
    "number_of_broker_nodes": 3,
    "broker_node_group_info": [
        {
            "instance_type": "kafka.m5.large",
            "storage_info": [{"ebs_storage_info": [{"volume_size": 100}]}],
        }
    ],
}


def _points(service: str, region: str) -> list[PricePoint]:
    out = []
    for line in ROWS.read_text(encoding="utf-8").splitlines():
        row = json.loads(line)
        if row["service"] != service or row["region"] != region:
            continue
        out.append(
            PricePoint(
                sku=row["sku"],
                usd_per_unit=Decimal(row["usd_per_unit"]),
                unit=row["unit"],
                tier_start=Decimal(row["tier_start"]),
                tier_end=None if row["tier_end"] is None else Decimal(row["tier_end"]),
                attributes=row["attributes"],
                snapshot_id="live",
            )
        )
    return out


def _selector(kind: str, owner: str, component: str) -> PriceSelector:
    catalog = Catalog.load_builtin()
    if kind == "hidden":
        rule = next(r for r in catalog.hidden_rules("aws") if r.id == owner)
        return next(c for c in rule.components if c.id == component).price
    model = catalog.cost_model(owner)
    assert model is not None
    return next(c for c in model.components if c.id == component).price


def _lookup(
    kind: str, owner: str, component: str, attrs: Mapping[str, Any], region: str
) -> tuple[list[str], PricePoint]:
    selector = _selector(kind, owner, component)
    model = Catalog.load_builtin().cost_model(owner)
    tables = model.tables if model is not None else {}
    activation = {"attrs": attrs, "region": region, "tables": tables}
    filters = render_filters(selector.filters, activation)
    assert isinstance(filters, dict), filters
    points = [
        p
        for p in _points(selector.service, region)
        if (selector.unit is None or p.unit == selector.unit)
        and filters_match(p.attributes, filters)
    ]
    matched = sorted({p.sku for p in points})
    selection = select_price(points, selector.model_copy(update={"filters": filters}))
    assert selection is not None, (owner, component, region, filters)
    return matched, selection.tiers[0]


CASES = [
    # kind, owner, component, attrs, region, sku, usage type, first-tier USD
    (
        "model",
        "aws_elasticache_cluster",
        "node_hours",
        REDIS,
        "ap-south-1",
        "XZTCQWH2CTD9RTXE.JRTCKXETXF",
        "APS3-NodeUsage:cache.t3.micro",
        "0.021",
    ),
    (
        "model",
        "aws_elasticache_cluster",
        "node_hours",
        REDIS,
        "us-east-1",
        "YJHUKPU3DN6YKD58.JRTCKXETXF",
        "NodeUsage:cache.t3.micro",
        "0.017",
    ),
    (
        "model",
        "aws_elasticache_cluster",
        "node_hours",
        VALKEY,
        "ap-south-1",
        "ZUJ9A5W94VSJ3DTD.JRTCKXETXF",
        "APS3-NodeUsage:cache.t3.micro",
        "0.0168",
    ),
    (
        "model",
        "aws_elasticache_replication_group",
        "node_hours",
        {**REDIS, "num_cache_clusters": 2},
        "ap-south-1",
        "XZTCQWH2CTD9RTXE.JRTCKXETXF",
        "APS3-NodeUsage:cache.t3.micro",
        "0.021",
    ),
    (
        "model",
        "aws_elasticache_cluster",
        "snapshot_storage",
        REDIS,
        "ap-south-1",
        "BURSAPKKKFYU5A92.JRTCKXETXF",
        "APS3-ElastiCache:BackupUsage",
        "0.085",
    ),
    (
        "model",
        "aws_elasticache_cluster",
        "snapshot_storage",
        VALKEY,
        "us-east-1",
        "2XE22ZNH57J5EQV8.JRTCKXETXF",
        "ElastiCache:BackupUsage:Valkey",
        "0.085",
    ),
    (
        "model",
        "aws_nat_gateway",
        "hours",
        {},
        "ap-south-1",
        "DJ4GYZ29AWV3WFQX.JRTCKXETXF",
        "APS3-NatGateway-Hours",
        "0.056",
    ),
    (
        "model",
        "aws_nat_gateway",
        "hours",
        {},
        "us-east-1",
        "M2YSHUBETB3JX4M4.JRTCKXETXF",
        "NatGateway-Hours",
        "0.045",
    ),
    (
        "hidden",
        "aws.nat_data_processing",
        "data_processed",
        {},
        "ap-south-1",
        "U3B5F5D6AU5THP8V.JRTCKXETXF",
        "APS3-NatGateway-Bytes",
        "0.056",
    ),
    (
        "hidden",
        "aws.nat_data_processing",
        "data_processed",
        {},
        "us-east-1",
        "59S5R83GFPUAGVR5.JRTCKXETXF",
        "NatGateway-Bytes",
        "0.045",
    ),
    (
        "model",
        "aws_db_instance",
        "backup_storage",
        {"engine": "postgres"},
        "ap-south-1",
        "VSC6FNMFVC2ECQQ3.JRTCKXETXF",
        "APS3-RDS:ChargedBackupUsage",
        "0.095",
    ),
    (
        "model",
        "aws_db_instance",
        "backup_storage",
        {"engine": "mysql"},
        "us-east-1",
        "K3UBKPV6YHHG5TMU.JRTCKXETXF",
        "RDS:ChargedBackupUsage",
        "0.095",
    ),
    (
        "model",
        "aws_db_instance",
        "backup_storage",
        {"engine": "sqlserver-ex"},
        "ap-south-1",
        "Y968YMT7AT9K4Q77.JRTCKXETXF",
        "APS3-RDS:ChargedBackupUsage",
        "0.095",
    ),
    (
        "model",
        "aws_s3_bucket",
        "put_requests",
        {},
        "ap-south-1",
        "UJ844B8DVMQUFJQP.JRTCKXETXF",
        "APS3-Requests-Tier1",
        "0.000005",
    ),
    (
        "model",
        "aws_s3_bucket",
        "get_requests",
        {},
        "ap-south-1",
        "SF3QQQMZGA3PPF33.JRTCKXETXF",
        "APS3-Requests-Tier2",
        "0.0000004",
    ),
    (
        "model",
        "aws_s3_bucket",
        "put_requests",
        {},
        "us-east-1",
        "E9YHNFENF4XQBZR6.JRTCKXETXF",
        "Requests-Tier1",
        "0.000005",
    ),
    (
        "model",
        "aws_s3_bucket",
        "get_requests",
        {},
        "us-east-1",
        "ZWQ6Q48CRJXX4FXE.JRTCKXETXF",
        "Requests-Tier2",
        "0.0000004",
    ),
    (
        "model",
        "aws_msk_cluster",
        "broker_hours",
        MSK,
        "ap-south-1",
        "UXZW8AVF2CK9YZ6Y.JRTCKXETXF",
        "APS3-Kafka.m5.large",
        "0.221",
    ),
    (
        "model",
        "aws_msk_cluster",
        "broker_hours",
        MSK,
        "us-east-1",
        "CBMW8TY4JC6XHKHM.JRTCKXETXF",
        "USE1-Kafka.m5.large",
        "0.21",
    ),
    (
        "model",
        "aws_msk_cluster",
        "broker_storage",
        MSK,
        "ap-south-1",
        "5UG4NJTJ3Y93FNM9.JRTCKXETXF",
        "APS3-Kafka.Storage.GP2",
        "0.114",
    ),
    (
        "model",
        "aws_msk_cluster",
        "broker_storage",
        MSK,
        "us-east-1",
        "65XV7TSGW9ZJSRYZ.JRTCKXETXF",
        "USE1-Kafka.Storage.GP2",
        "0.10",
    ),
    (
        "model",
        "aws_cloudfront_distribution",
        "data_out",
        {},
        "ap-south-1",
        "XVZYVSAH88373VKR.JRTCKXETXF",
        "IN-DataTransfer-Out-Bytes",
        "0.109",
    ),
    (
        "model",
        "aws_cloudfront_distribution",
        "data_out",
        {},
        "us-east-1",
        "GV2WFGX37Q9PDSHF.JRTCKXETXF",
        "US-DataTransfer-Out-Bytes",
        "0.085",
    ),
    (
        "model",
        "aws_cloudfront_distribution",
        "https_requests",
        {},
        "ap-south-1",
        "GJTTXSYXV43ANXTQ.JRTCKXETXF",
        "IN-Requests-Tier2-HTTPS",
        "0.0000012",
    ),
    (
        "model",
        "aws_cloudfront_distribution",
        "https_requests",
        {},
        "us-east-1",
        "NPFD6SEH9MXS8M4J.JRTCKXETXF",
        "US-Requests-Tier2-HTTPS",
        "0.000001",
    ),
]


@pytest.mark.parametrize(
    ("kind", "owner", "component", "attrs", "region", "sku", "usage", "price"),
    CASES,
    ids=[f"{c[1]}.{c[2]}-{c[4]}-{c[3].get('engine', '')}" for c in CASES],
)
def test_lookup_selects_the_standard_row(
    kind: str,
    owner: str,
    component: str,
    attrs: Mapping[str, Any],
    region: str,
    sku: str,
    usage: str,
    price: str,
) -> None:
    matched, chosen = _lookup(kind, owner, component, attrs, region)
    assert len(matched) == 1, f"{owner}.{component} in {region} matched {matched}"
    assert chosen.sku == sku
    assert chosen.attributes["usagetype"] == usage
    assert chosen.usd_per_unit == Decimal(price)


def test_standard_row_wins_over_variants_with_the_same_filters() -> None:
    """With loose filters, the standard row still beats the variants at any price."""
    points = _points("AmazonElastiCache", "ap-south-1") + _points("AmazonEC2", "ap-south-1")
    points += _points("AmazonS3", "ap-south-1")
    loose = [
        (
            {
                "productFamily": "Cache Instance",
                "instanceType": "cache.t3.micro",
                "cacheEngine": "Redis",
            },
            "APS3-NodeUsage:cache.t3.micro",
        ),
        (
            {"productFamily": "NAT Gateway", "usagetype_suffix": "NatGateway-Hours"},
            "APS3-NatGateway-Hours",
        ),
        ({"productFamily": "API Request", "group": "S3-API-Tier1"}, "APS3-Requests-Tier1"),
    ]
    for filters, usage in loose:
        selection = select_price(points, PriceSelector(service="x", filters=filters))
        assert selection is not None
        assert selection.tiers[0].attributes["usagetype"] == usage
        assert selection.alternatives
