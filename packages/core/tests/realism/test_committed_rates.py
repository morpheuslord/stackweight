"""Reservations and savings plans at the rates of the price lists, read as they are fetched.

``prices/commitments.jsonl`` holds the rows of the AWS Price List Bulk API and of the Azure Retail
Prices API for the machines below: on demand, reserved and savings plan. AWS rows went through the
same reader as a real download, so their attributes have the names a snapshot has.
"""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from decimal import Decimal
from functools import cache
from typing import Any, Final

import pytest
from support.realism import REALISM, estimate

from stackweight.pricing.fetchers.base import PriceRow
from stackweight.pricing.snapshot_file import SnapshotHeader
from stackweight.pricing.snapshot_source import SnapshotPriceSource

YEAR: Final = 8760
MONTH: Final = 730

MACHINES: Final[dict[str, dict[str, Any]]] = {
    "aws_instance.web": {
        "instance_type": "m5.large",
        "operating_system": "Linux",
        "tenancy": "default",
    },
    "aws_elasticache_cluster.cache": {
        "engine": "redis",
        "engine_version": "7.1",
        "node_type": "cache.m5.large",
        "num_cache_nodes": 1,
    },
    "aws_db_instance.main": {
        "engine": "postgres",
        "engine_version": "16.4",
        "instance_class": "db.m5.large",
        "allocated_storage": 100,
        "storage_type": "gp3",
        "multi_az": True,
    },
    "azurerm_linux_virtual_machine.vm": {
        "size": "Standard_D2s_v5",
        "os_disk": [{"storage_account_type": "Premium_LRS", "disk_size_gb": 128}],
    },
    "azurerm_postgresql_flexible_server.db": {
        "sku_name": "GP_Standard_D2s_v3",
        "storage_mb": 131072,
        "version": "16",
    },
    "azurerm_mssql_database.db": {
        "sku_name": "GP_Gen5_4",
        "max_size_gb": 32,
        "license_type": "BasePrice",
    },
    "azurerm_service_plan.site": {"os_type": "Linux", "sku_name": "P1v3", "worker_count": 1},
}


@cache
def _prices() -> SnapshotPriceSource:
    lines = (REALISM / "prices" / "commitments.jsonl").read_text(encoding="utf-8").splitlines()
    rows = [
        PriceRow.model_validate({"effective_from": date(2026, 12, 25), **json.loads(line)})
        for line in lines[1:]
    ]
    headers = {
        provider: SnapshotHeader(
            provider=provider,
            source="realism",
            created_at=datetime(2026, 12, 25, tzinfo=UTC),
            row_count=len(rows),
            sha256_of_rows="0" * 64,
        )
        for provider in ("aws", "azure")
    }
    return SnapshotPriceSource(headers, rows)


# On demand an hour, committed an hour and paid up front, as the price lists have them. The
# number at the end is how many are bought: two vCores, four vCores, one of the others.
RATES: Final = [
    ("aws_instance.web", "reserved", 1, "no_upfront", "0.096", "0.060", 0, 1),
    ("aws_instance.web", "reserved", 1, "partial_upfront", "0.096", "0.029", 252, 1),
    ("aws_instance.web", "reserved", 1, "all_upfront", "0.096", "0", 494, 1),
    ("aws_instance.web", "reserved", 3, "no_upfront", "0.096", "0.041", 0, 1),
    ("aws_instance.web", "reserved", 3, "all_upfront", "0.096", "0", 949, 1),
    ("aws_elasticache_cluster.cache", "reserved", 1, "no_upfront", "0.156", "0.106", 0, 1),
    ("aws_elasticache_cluster.cache", "reserved", 3, "partial_upfront", "0.156", "0.037", 984, 1),
    ("aws_db_instance.main", "reserved", 1, "no_upfront", "0.356", "0.228", 0, 1),
    ("aws_db_instance.main", "reserved", 1, "all_upfront", "0.356", "0", 1864, 1),
    # An Azure reservation is priced for its whole term, however it is paid.
    ("azurerm_linux_virtual_machine.vm", "reserved", 1, "no_upfront", "0.096", "0", 519, 1),
    ("azurerm_linux_virtual_machine.vm", "reserved", 3, "no_upfront", "0.096", "0", 997, 1),
    (
        "azurerm_linux_virtual_machine.vm",
        "savings_plan",
        3,
        "no_upfront",
        "0.096",
        "0.0441792",
        0,
        1,
    ),
    ("azurerm_postgresql_flexible_server.db", "reserved", 1, "no_upfront", "0.0855", "0", 449, 2),
    ("azurerm_postgresql_flexible_server.db", "reserved", 3, "no_upfront", "0.0855", "0", 899, 2),
    ("azurerm_mssql_database.db", "reserved", 1, "no_upfront", "0.152217", "0", 867, 4),
    ("azurerm_mssql_database.db", "reserved", 3, "no_upfront", "0.152217", "0", 1800, 4),
    ("azurerm_service_plan.site", "reserved", 1, "no_upfront", "0.155", "0", 885, 1),
    ("azurerm_service_plan.site", "savings_plan", 3, "no_upfront", "0.155", "0.08525", 0, 1),
]  # fmt: skip


@pytest.mark.parametrize(
    ("address", "kind", "years", "payment", "on_demand", "hourly", "upfront", "bought"), RATES
)
def test_a_commitment_costs_what_the_price_list_says(
    address: str,
    kind: str,
    years: int,
    payment: str,
    on_demand: str,
    hourly: str,
    upfront: int,
    bought: int,
) -> None:
    provider = "aws" if address.startswith("aws") else "azure"
    plan = {
        "provider": provider,
        "kind": kind,
        "coverage_pct": 100,
        "term_years": years,
        "payment": payment,
    }
    found = estimate({address: MACHINES[address]}, source=_prices(), commitments=[plan])
    (line,) = [i for i in found.line_items if i.component_id == f"adjustment:{kind}"]
    committed = Decimal(hourly) + Decimal(upfront) / (years * YEAR)
    by_hand = bought * MONTH * (committed - Decimal(on_demand))
    assert line.monthly_usd is not None
    assert abs(line.monthly_usd - by_hand) < Decimal("0.005")
