"""How much of each price the Azure types that were priced last need, and under which name.

Every price is a dollar and a month has 100 hours, so the amounts are quantities. The names are
compared with Azure's own list by the weekly price check, and the amounts of some with
Microsoft's pages.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from support.estimating import AnyPrice, resource
from support.resources import stack_of

from stackweight.catalog import Catalog
from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.engine import EstimateEngine
from stackweight.graph.build import build_graph
from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.pricing.source import InstanceSpec, PricePoint, PriceQuery

CATALOG = Catalog.load_builtin()
NAMES = ("productName", "skuName", "meterName")


class _Asked(AnyPrice):
    """A dollar for every price, a note of each that was asked for, and machines of 16 vCPUs."""

    def find(self, query: PriceQuery) -> list[PricePoint]:
        self.queries.append(query)
        blank = dict.fromkeys(NAMES, "any")
        return [
            point.model_copy(update={"attributes": {**blank, **point.attributes}})
            for point in super().find(query)
        ]

    def instance_spec(self, provider: str, instance_type: str, region: str) -> InstanceSpec | None:
        return InstanceSpec(vcpu=16, memory_gib=128, network_gbps=None, ebs_mbps=None)

    def names(self) -> list[str]:
        asked = (query.filters for query in self.queries)
        return [" | ".join(names[key] for key in NAMES if key in names) for names in asked]


def _charges(
    stack: ParsedStack, usage: dict[str, Any], allowances: bool = False
) -> tuple[dict[str, float], list[str], dict[str, str]]:
    prices = _Asked()
    settings = PricingAdjustments(month_hours=100, free_allowances=allowances)
    found = EstimateEngine(CATALOG, prices).estimate(build_graph(stack, CATALOG), usage, settings)
    charges = {
        f"{item.address} {item.component_id}": float(item.monthly_usd)
        for item in found.line_items
        if item.monthly_usd is not None
    }
    reasons = {item.address: item.reason or "" for item in found.line_items if item.reason}
    return charges, prices.names(), {**found.resource_reasons, **reasons}


def _one(
    type_: str, attrs: dict[str, Any], usage: dict[str, Any] | None = None, **settings: bool
) -> tuple[dict[str, float], list[str], str]:
    item = resource(f"{type_}.x", attrs=attrs, region="eastus")
    charges, names, reasons = _charges(
        stack_of([item], []), {item.address: usage or {}}, **settings
    )
    only = {key.split(" ")[1]: value for key, value in charges.items()}
    return only, names, reasons.get(item.address, "")


@pytest.mark.parametrize(
    ("type_", "attrs", "usage", "expected"),
    [
        (
            "azurerm_dashboard_grafana",
            {},
            {"active_users": 7},
            {"standard_units": 200, "active_users": 7},
        ),
        (
            "azurerm_dashboard_grafana",
            {"sku_size": "X2", "zone_redundancy_enabled": True},
            {"active_users": 0},
            {"standard_units": 400, "zone_redundancy_units": 200, "active_users": 0},
        ),
        (
            "azurerm_dashboard_grafana",
            {"sku": "Essential"},
            {"active_users": 3},
            {"active_users": 3},
        ),
        ("azurerm_stream_analytics_job", {"streaming_units": 6}, {}, {"streaming_units": 600}),
        (
            "azurerm_stream_analytics_job",
            {"streaming_units": 3, "sku_name": "StandardV2"},
            {"running_hours_per_month": 30},
            {"v2_streaming_units": 10},
        ),
        (
            "azurerm_stream_analytics_job",
            {"streaming_units": 20, "sku_name": "StandardV2"},
            {},
            {"v2_streaming_units": 200},
        ),
        (
            "azurerm_stream_analytics_job",
            {"streaming_units": 3, "stream_analytics_cluster_id": "/c"},
            {},
            {},
        ),
        (
            "azurerm_cognitive_deployment",
            {
                "model": [{"format": "OpenAI", "name": "gpt-4.1", "version": "2025-04-14"}],
                "sku": [{"name": "GlobalStandard", "capacity": 10}],
            },
            {"input_tokens_per_month": 5_000_000, "output_tokens_per_month": 1_000_000},
            {"input_tokens": 5000, "output_tokens": 1000},
        ),
        (
            "azurerm_cognitive_deployment",
            {"model": [{"name": "gpt-5"}], "sku": [{"name": "DataZoneStandard"}]},
            {"input_tokens_per_month": 5_000_000},
            {"input_tokens_1m": 5, "output_tokens_1m": 1},
        ),
        (
            "azurerm_cognitive_deployment",
            {"model": [{"name": "o3"}], "sku": [{"name": "ProvisionedManaged", "capacity": 50}]},
            {},
            {"provisioned_units": 5000},
        ),
        (
            "azurerm_cognitive_account",
            {"kind": "SpeechServices", "sku_name": "S0"},
            {"transcribed_hours_per_month": 12, "synthesized_characters_per_month": 2_000_000},
            {"speech_to_text": 12, "text_to_speech": 2},
        ),
        ("azurerm_cognitive_account", {"kind": "OpenAI", "sku_name": "S0"}, {}, {}),
        ("azurerm_cognitive_account", {"kind": "SpeechServices", "sku_name": "F0"}, {}, {}),
    ],
)
def test_what_a_resource_uses(
    type_: str, attrs: dict[str, Any], usage: dict[str, Any], expected: dict[str, float]
) -> None:
    charges, _, _ = _one(type_, attrs, usage)
    assert charges == pytest.approx(expected)


@pytest.mark.parametrize(
    ("name", "version", "sku", "asked"),
    [
        ("gpt-4o", "2024-11-20", "GlobalStandard", "gpt 4o 1120 Inp glbl Tokens"),
        ("gpt-4o", "2024-08-06", "Standard", "gpt-4o-0806-Inp-regnl Tokens"),
        ("gpt-5-mini", "2025-08-07", "GlobalStandard", "GPT 5 Mini Inpt Glbl 1M Tokens"),
        ("text-embedding-3-small", "1", "Standard", "text-embedding-3-small-regional Tokens"),
    ],
)
def test_the_price_follows_the_model_and_where_it_runs(
    name: str, version: str, sku: str, asked: str
) -> None:
    attrs = {"model": [{"name": name, "version": version}], "sku": [{"name": sku}]}
    _, names, _ = _one("azurerm_cognitive_deployment", attrs)
    assert names[0].split(" | ")[-1] == asked


@pytest.mark.parametrize(
    "attrs",
    [
        {"model": [{"name": "gpt-4o", "version": "2024-05-13"}], "sku": [{"name": "Standard"}]},
        {"model": [{"name": "gpt-4.1"}], "sku": [{"name": "GlobalBatch"}]},
        {"model": [{"name": "something-new"}], "sku": [{"name": "GlobalStandard"}]},
    ],
)
def test_a_model_that_is_not_known_says_so(attrs: dict[str, Any]) -> None:
    charges, _, reason = _one("azurerm_cognitive_deployment", attrs)
    assert charges == {}
    assert "outside service" in reason


SQL = """
provider "azurerm" {
  features {}
}
resource "azurerm_windows_virtual_machine" "db" {
  location = "East US"
  size     = "Standard_E16s_v5"
  source_image_reference {
    publisher = "MicrosoftSQLServer"
    offer     = "sql2022-ws2022"
    sku       = "IMAGE"
    version   = "latest"
  }
}
resource "azurerm_mssql_virtual_machine" "db" {
  virtual_machine_id = azurerm_windows_virtual_machine.db.id
  sql_license_type   = "LICENCE"
}
"""


@pytest.mark.parametrize(
    ("image", "licence", "asked"),
    [
        ("standard-gen2", "PAYG", "SQL Server Standard | 16 vCPU VM"),
        ("enterprise-gen2", "PAYG", "SQL Server Enterprise | 16 vCPU VM"),
        ("sqldev-gen2", "PAYG", None),
        ("enterprise-gen2", "AHUB", None),
    ],
)
def test_a_sql_server_licence_follows_the_machine_and_its_image(
    tmp_path: Path, image: str, licence: str, asked: str | None
) -> None:
    code = SQL.replace("IMAGE", image).replace("LICENCE", licence)
    (tmp_path / "main.tf").write_text(code, encoding="utf-8")
    charges, names, _ = _charges(parse_stack(tmp_path, ParseOptions()), {})
    assert charges.get("azurerm_mssql_virtual_machine.db licence_hours") == (100 if asked else None)
    assert (asked in names) if asked else not any("SQL Server" in name for name in names)


COPIED = """
provider "azurerm" {
  features {}
}
resource "azurerm_managed_disk" "first" {
  location             = "East US"
  storage_account_type = "Premium_LRS"
  disk_size_gb         = 64
}
resource "azurerm_snapshot" "s" {
  location      = "East US"
  source_uri    = azurerm_managed_disk.first.id
  create_option = "Copy"
}
resource "azurerm_virtual_machine_implicit_data_disk_from_source" "copy" {
  virtual_machine_id = azurerm_linux_virtual_machine.m.id
  disk_size_gb       = 200
  source_resource_id = azurerm_snapshot.s.id
}
resource "azurerm_linux_virtual_machine" "m" {
  location = "East US"
  size     = "Standard_D2s_v5"
}
"""


def test_a_copied_disk_has_the_type_of_its_source_and_its_own_size(tmp_path: Path) -> None:
    (tmp_path / "main.tf").write_text(COPIED, encoding="utf-8")
    charges, names, _ = _charges(parse_stack(tmp_path, ParseOptions()), {})
    copy = "azurerm_virtual_machine_implicit_data_disk_from_source.copy disk"
    assert charges[copy] == 1
    assert "Premium SSD Managed Disks | P15 LRS Disk" in names


def test_the_disks_of_an_sap_system_are_counted_for_each_machine() -> None:
    def machines(count: int, **more: Any) -> list[dict[str, Any]]:
        size = [{"virtual_machine_size": "Standard_D4s_v5"}]
        return [{"instance_count": count, "virtual_machine_configuration": size, **more}]

    volume = {
        "volume_name": "data",
        "number_of_disks": 3,
        "size_in_gb": 128,
        "sku_name": "Premium_LRS",
    }
    layout = {
        "application_server_configuration": machines(3),
        "central_server_configuration": machines(1),
        "database_server_configuration": machines(2, disk_volume_configuration=[volume]),
    }
    charges, names, _ = _one(
        "azurerm_workloads_sap_three_tier_virtual_instance", {"three_tier_configuration": [layout]}
    )
    assert charges == {
        "application_hours": 300,
        "central_hours": 100,
        "database_hours": 200,
        "volume_1": 6,
    }
    assert "Premium SSD Managed Disks | P10 LRS Disk" in names


@pytest.mark.parametrize(
    ("type_", "attrs", "usage", "used", "free"),
    [
        (
            "azurerm_healthcare_fhir_service",
            {},
            {"stored_bytes": 3 * 1024**3, "operations_per_month": 0},
            3,
            1,
        ),
        ("azurerm_arc_kubernetes_flux_configuration", {}, {"arc_cluster_vcpus": 10}, 10, 6),
        (
            "azurerm_maps_account",
            {},
            {"map_tiles_per_month": 20_000, "searches_per_month": 0},
            20,
            5,
        ),
    ],
)
def test_what_microsoft_gives_away_each_month_is_taken_off(
    type_: str, attrs: dict[str, Any], usage: dict[str, Any], used: float, free: float
) -> None:
    charges, _, _ = _one(type_, attrs, usage, allowances=True)
    assert charges.pop("adjustment:free_allowance") == -free
    assert sum(charges.values()) == used


TEMPLATE = {
    "$schema": "https://schema.management.azure.com/schemas/2019-04-01/deploymentTemplate.json#",
    "contentVersion": "1.0.0.0",
    "resources": [
        {
            "type": "Microsoft.Dashboard/grafana",
            "apiVersion": "2024-10-01",
            "name": "g",
            "location": "eastus",
            "sku": {"name": "Standard", "size": "X2"},
            "properties": {"zoneRedundancy": "Enabled"},
        },
        {
            "type": "Microsoft.StreamAnalytics/streamingjobs",
            "apiVersion": "2021-10-01-preview",
            "name": "edge",
            "location": "eastus",
            "properties": {"jobType": "Edge"},
        },
        {
            "type": "Microsoft.DocumentDB/cassandraClusters/dataCenters",
            "apiVersion": "2024-05-15",
            "name": "c/d",
            "properties": {
                "dataCenterLocation": "eastus",
                "nodeCount": 3,
                "sku": "Standard_E8s_v5",
                "diskSku": "P30",
                "diskCapacity": 2,
            },
        },
        {
            "type": "Microsoft.Insights/webtests",
            "apiVersion": "2022-06-15",
            "name": "steps",
            "location": "eastus",
            "properties": {"Kind": "multistep", "Enabled": True},
        },
    ],
}


def test_a_template_of_azure_gives_the_same_settings(tmp_path: Path) -> None:
    (tmp_path / "azuredeploy.json").write_text(json.dumps(TEMPLATE), encoding="utf-8")
    charges, _, _ = _charges(parse_stack(tmp_path, ParseOptions()), {})
    found = {key.split(".")[-1].split(" ", 1)[1]: value for key, value in charges.items()}
    assert found["standard_units"] == 400
    assert found["zone_redundancy_units"] == 200
    assert found["edge_devices"] == 10
    assert found["disks"] == 6
    assert found["multistep_test"] == 1
