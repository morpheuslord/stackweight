"""What Azure's security services bill: how many of what a stack has, and on which resource.

The prices are made up, round ones that tell the meters apart. The names of the meters are the
ones Microsoft bills under.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from support.estimating import MemoryPrices

from stackweight.catalog import Catalog
from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.engine import EstimateEngine
from stackweight.graph.build import build_graph
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack

DEFENDER = "Microsoft Defender for Cloud"
METERS = (
    (DEFENDER, "Microsoft Defender for Servers", "Standard P1", "Standard P1 Node"),
    (DEFENDER, "Microsoft Defender for Servers", "Standard P2", "Standard P2 Node"),
    (DEFENDER, "Microsoft Defender for SQL", "Standard", "Standard Instance"),
    (DEFENDER, "Microsoft Defender for MySQL", "Standard", "Standard Node"),
    (DEFENDER, "Microsoft Defender for PostgreSQL", "Standard", "Standard Node"),
    (DEFENDER, "Microsoft Defender for Azure Cosmos DB", "Standard", "Standard 100 RU/s"),
    (DEFENDER, "Microsoft Defender for Storage", "Standard", "Standard Node"),
    (
        *(DEFENDER, "Microsoft Defender for Storage"),
        *("Malware Scanning", "Malware Scanning Data Ingested"),
    ),
    (
        *(DEFENDER, "Microsoft Defender for Containers"),
        *("Standard vCore", "Standard vCore vCore Pack"),
    ),
    (DEFENDER, "Microsoft Defender for App Service", "Standard", "Standard Node"),
    (DEFENDER, "Microsoft Defender for Key Vault", "Per node Std", "Per node Std Node"),
    (DEFENDER, "Microsoft Defender for Resource Manager", "Per node Std", "Per node Std Node"),
    ("Sentinel", "Sentinel", "Pay-as-you-go", "Pay-as-you-go Analysis"),
    (
        *("Sentinel", "Sentinel"),
        *("200 GB Commitment Tier", "200 GB Commitment Tier Capacity Reservation"),
    ),
    ("Log Analytics", "Log Analytics", "Analytics Logs", "Analytics Logs Data Ingestion"),
    ("Log Analytics", "Log Analytics", "Analytics Logs", "Analytics Logs Data Retention"),
    (
        *("Azure Monitor", "Azure Monitor"),
        *("200 GB Commitment Tier", "200 GB Commitment Tier Capacity Reservation"),
    ),
)
STACK = """
provider "azurerm" {
  features {}
}
resource "azurerm_storage_account" "s" {
  count                    = 3
  name                     = "s${count.index}"
  location                 = "West Europe"
  account_tier             = "Standard"
  account_replication_type = "LRS"
}
resource "azurerm_linux_virtual_machine_scale_set" "web" {
  location  = "West Europe"
  sku       = "Standard_D4s_v5"
  instances = 4
}
resource "azurerm_linux_virtual_machine" "one" {
  location = "West Europe"
  size     = "Standard_D2s_v5"
}
resource "azurerm_kubernetes_cluster" "k" {
  location = "West Europe"
  default_node_pool {
    node_count = 3
    vm_size    = "a size nobody knows"
  }
}
resource "azurerm_key_vault" "v" {
  location = "West Europe"
  sku_name = "standard"
}
resource "azurerm_mssql_server" "a" {
  location = "North Europe"
}
resource "azurerm_mssql_server" "b" {
  location = "North Europe"
}
resource "azurerm_service_plan" "p" {
  location = "West Europe"
  sku_name = "P1v3"
}
resource "azurerm_postgresql_flexible_server" "p" {
  location = "West Europe"
}
resource "azurerm_cosmosdb_account" "c" {
  location = "West Europe"
}
"""


def plan(resource_type: str, more: str = "") -> str:
    return f"""
resource "azurerm_security_center_subscription_pricing" "plan" {{
  tier          = "Standard"
  resource_type = "{resource_type}"
  {more}
}}
"""


def prices() -> MemoryPrices:
    source = MemoryPrices()
    for region in ("westeurope", "northeurope", "Global"):
        for service, product, sku, meter in METERS:
            source.add(
                f"{product} {meter} {region}",
                "1",
                provider="azure",
                service=service,
                region=region,
                unit="1",
                productName=product,
                skuName=sku,
                meterName=meter,
            )
        source.add(
            f"posture {region}",
            "1",
            provider="azure",
            service=DEFENDER,
            region=region,
            unit="1",
            productName="Microsoft Defender CSPM",
            skuName="Standard",
            meterName="Standard Node",
        )
    return source


def charges(
    folder: Path, code: str, usage: dict[str, dict[str, float]] | None = None
) -> dict[str, float]:
    """Return the monthly cost of each charge of the security services and the workspaces."""
    (folder / "main.tf").write_text(code, encoding="utf-8")
    catalog = Catalog.load_builtin()
    graph = build_graph(parse_stack(folder, ParseOptions()), catalog)
    settings = PricingAdjustments(month_hours=100, free_allowances=False)
    result = EstimateEngine(catalog, prices()).estimate(graph, usage or {}, settings)
    wanted = ("security", "log_analytics", "application_insights")
    return {
        f"{item.address.split('.', 1)[1]} {item.component_id}": float(item.monthly_usd)
        for item in result.line_items
        if any(word in item.address for word in wanted) and item.monthly_usd is not None
    }


@pytest.mark.parametrize(
    ("code", "expected"),
    [
        (plan("VirtualMachines"), {"plan servers": 500}),
        (plan("VirtualMachines", 'subplan = "P1"'), {"plan servers": 500}),
        (plan("SqlServers"), {"plan sql_servers": 200}),
        (plan("StorageAccounts"), {"plan storage_accounts": 300}),
        (plan("Containers"), {"plan container_vcpus": 600}),
        (plan("KeyVaults"), {"plan key_vaults": 100}),
        (plan("Arm"), {"plan subscription": 100}),
        (plan("AppServices"), {"plan app_service_instances": 100}),
        (plan("CosmosDbs"), {"plan cosmos_request_units": 1000}),
        (
            plan("OpenSourceRelationalDatabases"),
            {"plan mysql_servers": 0, "plan postgresql_servers": 1},
        ),
        # 5 machines, 6 / 4 nodes, 3 accounts, 2 SQL servers and a PostgreSQL server.
        (plan("CloudPosture"), {"plan posture": 1250}),
    ],
    ids=lambda value: (
        value.split('resource_type = "')[1].split('"')[0] if isinstance(value, str) else ""
    ),
)
def test_a_plan_bills_what_the_stack_has(
    tmp_path: Path, code: str, expected: dict[str, float]
) -> None:
    assert charges(tmp_path, STACK + code) == pytest.approx(expected)


def test_a_free_plan_costs_nothing(tmp_path: Path) -> None:
    assert charges(tmp_path, STACK + plan("KeyVaults").replace("Standard", "Free")) == {}


def test_a_count_somebody_gave_wins(tmp_path: Path) -> None:
    usage = {"azurerm_security_center_subscription_pricing.plan": {"protected_machines": 40}}
    assert charges(tmp_path, STACK + plan("VirtualMachines"), usage) == {"plan servers": 4000}


def test_an_account_with_its_own_setting_is_billed_once(tmp_path: Path) -> None:
    own = """
resource "azurerm_security_center_storage_defender" "own" {
  storage_account_id                          = azurerm_storage_account.s[0].id
  malware_scanning_on_upload_enabled          = true
  malware_scanning_on_upload_cap_gb_per_month = 4
}
resource "azurerm_mssql_server_security_alert_policy" "own" {
  server_name = azurerm_mssql_server.a.name
  state       = "Enabled"
}
"""
    found = charges(tmp_path, STACK + plan("StorageAccounts") + own)
    assert found == {
        "plan storage_accounts": 200,
        "own storage_account": 100,
        "own malware_scanning": 4,
        "own defender": 100,
    }


WORKSPACE = """
provider "azurerm" {
  features {}
}
resource "azurerm_log_analytics_workspace" "w" {
  location          = "West Europe"
  retention_in_days = 60
  MORE
}
resource "azurerm_application_insights" "app" {
  location     = "West Europe"
  workspace_id = azurerm_log_analytics_workspace.w.id
}
"""
ONBOARDED = """
resource "azurerm_sentinel_log_analytics_workspace_onboarding" "o" {
  workspace_id = azurerm_log_analytics_workspace.w.id
}
"""
SOLUTION = """
resource "azurerm_log_analytics_solution" "o" {
  solution_name         = "SecurityInsights"
  workspace_resource_id = azurerm_log_analytics_workspace.w.id
}
"""
LOGS = {
    "azurerm_log_analytics_workspace.w": {
        "log_bytes_ingested_per_month": 50 * 1024.0**3,
        "retained_bytes": 1024.0**3,
    },
    "azurerm_application_insights.app": {"log_bytes_ingested_per_month": 1024.0**3},
}


def test_logs_have_one_price_with_sentinel_and_another_without(tmp_path: Path) -> None:
    code = WORKSPACE.replace("MORE", "")
    assert charges(tmp_path, code, LOGS) == {
        "w ingestion": 50,
        "w retention": 1,
        "app ingestion": 1,
    }
    for sentinel in (ONBOARDED, SOLUTION):
        # The first 90 days are included with Sentinel.
        found = charges(tmp_path, code + sentinel, LOGS)
        assert found == {"w sentinel_ingestion": 50, "app sentinel_ingestion": 1}
    other = SOLUTION.replace("SecurityInsights", "ContainerInsights")
    assert "w ingestion" in charges(tmp_path, code + other, LOGS)


def test_a_commitment_tier_is_billed_by_the_day(tmp_path: Path) -> None:
    tier = 'sku = "CapacityReservation"\n  reservation_capacity_in_gb_per_day = 200'
    code = WORKSPACE.replace("MORE", tier)
    assert charges(tmp_path, code)["w commitment_tier"] == pytest.approx(100 / 24)
    found = charges(tmp_path, code + ONBOARDED)
    assert found["w sentinel_commitment_tier"] == pytest.approx(100 / 24)
    assert "w commitment_tier" not in found
