"""Charges that start on a day, and settings that cost less, at the provider's own prices.

The days are those of the release calendars in the catalog's ``aws/tables.yaml``.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Final

import pytest
from support.realism import dollars, estimate, official_prices

from stackweight.estimate.model import Estimate
from stackweight.pricing.source import InstanceSpec, PricePoint, PriceQuery, PriceSource

SIZES: Final = {"db.m5.large": 2, "db.r5.large": 2, "db.t3.medium": 2}


class PricesOf:
    """The official prices as if their snapshot had been made on ``day``."""

    def __init__(self, day: str, prices: PriceSource) -> None:
        self._day = day.replace("-", "")
        self._prices = prices

    def find(self, query: PriceQuery) -> list[PricePoint]:
        return self._prices.find(query)

    def snapshot_id(self, provider: str) -> str:
        return f"{provider}-{self._day}T000000Z-0123456789ab"

    def instance_spec(self, provider: str, instance_type: str, region: str) -> InstanceSpec | None:
        vcpu = SIZES.get(instance_type)
        if vcpu is None:
            return self._prices.instance_spec(provider, instance_type, region)
        return InstanceSpec(vcpu=vcpu, memory_gib=8, network_gbps=None, ebs_mbps=None)


def _database(engine: str, version: str, size: str = "db.m5.large") -> dict[str, dict[str, Any]]:
    return {
        "aws_db_instance.d": {
            "engine": engine,
            "engine_version": version,
            "instance_class": size,
            "allocated_storage": 20,
            "storage_type": "gp3",
            "multi_az": False,
        }
    }


def _search(version: str) -> dict[str, dict[str, Any]]:
    nodes = {"instance_type": "m5.large.search", "instance_count": 2}
    return {"aws_opensearch_domain.s": {"engine_version": version, "cluster_config": [nodes]}}


def _cluster(version: str, **extra: Any) -> dict[str, dict[str, Any]]:
    return {"aws_eks_cluster.k": {"version": version, **extra}}


def _cache(version: str, engine: str = "redis") -> dict[str, dict[str, Any]]:
    return {
        "aws_elasticache_replication_group.r": {
            "engine": engine,
            "engine_version": version,
            "node_type": "cache.m5.large",
            "num_node_groups": 2,
            "replicas_per_node_group": 1,
            "snapshot_retention_limit": 0,
        }
    }


STARTS: Final[list[tuple[str, dict[str, dict[str, Any]], str, str]]] = [
    # (the day of the prices, the stack, dollars an hour of extended support, why)
    ("2026-12-01", _cluster("1.34"), "0", "the last day of standard support"),
    ("2026-12-02", _cluster("1.34"), "0.50", "charged from the start of the day it ends"),
    ("2026-12-25", _cluster("1.33"), "0.50", "past its end"),
    ("2026-12-25", _cluster("1.36"), "0", "in standard support"),
    (
        "2026-12-25",
        _cluster("1.33", upgrade_policy=[{"support_type": "STANDARD"}]),
        "0",
        "AWS upgrades the cluster instead",
    ),
    ("2026-02-28", _database("postgres", "13.4"), "0", "the last day of standard support"),
    ("2026-12-25", _database("postgres", "13.4"), "0.20", "2 vCPUs at 0.10 dollars"),
    ("2028-03-01", _database("postgres", "13.4"), "0.40", "year three costs twice as much"),
    ("2026-12-25", _database("postgres", "11.22"), "0.40", "in year three since April 2026"),
    ("2026-12-25", _database("mysql", "8.0.35"), "0.20", "since August 2026"),
    ("2026-07-31", _database("mysql", "8.0.35"), "0", "the last day of standard support"),
    ("2026-12-25", _database("postgres", "16.4"), "0", "in standard support"),
    ("2026-12-25", _database("mariadb", "10.6"), "0", "MariaDB has no extended support"),
    ("2026-12-25", _cache("5.0.6"), "0.50", "80% on top of 4 nodes at 0.156 dollars"),
    ("2026-01-31", _cache("5.0.6"), "0", "the last day of standard support"),
    ("2026-12-25", _cache("7.1"), "0", "in standard support"),
    ("2026-12-25", _search("OpenSearch_1.2"), "0.284", "as much as the two nodes themselves"),
    ("2026-11-06", _search("OpenSearch_1.2"), "0.052", "8 normalized units at 0.0065 dollars"),
    ("2026-12-25", _search("OpenSearch_2.19"), "0", "in standard support until November 2027"),
]


def _extended_support(est: Estimate) -> Decimal:
    items = [i for i in est.line_items if (i.component_id or "").startswith("extended_support")]
    assert all(i.priced for i in items), [i.reason for i in items]
    return dollars(items)


@pytest.mark.parametrize(
    ("day", "stack", "an_hour", "why"), STARTS, ids=[f"{s[3]}-{n}" for n, s in enumerate(STARTS)]
)
def test_extended_support_starts_on_its_day(
    day: str, stack: dict[str, dict[str, Any]], an_hour: str, why: str
) -> None:
    est = estimate(stack, source=PricesOf(day, official_prices()), month_hours=1)
    assert _extended_support(est) == Decimal(an_hour), why


def test_a_newer_setting_is_offered_with_what_it_saves() -> None:
    stack = {
        **_cache("7.1"),
        **_cluster("1.33"),
        "aws_ebs_volume.small": {"type": "gp2", "size": 100},
        "aws_ebs_volume.large": {"type": "gp2", "size": 2000},
    }
    prices = PricesOf("2026-12-25", official_prices())
    est = estimate(stack, source=prices)
    offers = {(o.address, o.id): o for o in est.alternatives}
    assert offers.keys() == {
        ("aws_elasticache_replication_group.r", "aws.valkey"),
        ("aws_eks_cluster.k", "aws.eks_standard_support"),
        # Beyond 1,000 GB a gp2 volume has more IOPS than gp3 gives for nothing.
        ("aws_ebs_volume.small", "aws.gp3_volume"),
    }
    valkey = offers[("aws_elasticache_replication_group.r", "aws.valkey")]
    assert valkey.replaces_usd == 4 * 730 * Decimal("0.156")
    assert valkey.saving_usd == valkey.replaces_usd / 5
    assert offers[("aws_ebs_volume.small", "aws.gp3_volume")].saving_usd == Decimal(2)
    assert offers[("aws_eks_cluster.k", "aws.eks_standard_support")].saving_usd == 365


def test_no_offer_for_what_already_costs_less() -> None:
    stack = {**_cache("8.0", engine="valkey"), "aws_ebs_volume.v": {"type": "gp3", "size": 100}}
    est = estimate(stack, source=PricesOf("2026-12-25", official_prices()))
    assert est.alternatives == []
