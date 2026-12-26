"""Charges that a setting of the code brings, against the providers' prices of 26 December 2026.

Each case is a small stack with the bill worked out by hand from the provider's pricing page. The
rows are those of the AWS and Azure price lists, with their neighbours that must not be taken.
"""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass, field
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

ROWS = (
    Path(__file__).parents[1] / "fixtures" / "pricing" / "snapshots" / "charges_in_full.rows.jsonl"
)
GIB = 1024.0**3
AWS = 'provider "aws" { region = "us-east-1" }\n'
AZURE = """
provider "azurerm" { features {} }
resource "azurerm_resource_group" "g" {
  name = "g"
  location = "eastus"
}
"""


@dataclass(frozen=True)
class Case:
    """A stack, its usage and what each charge comes to; ``None`` is said to have no price."""

    code: str
    bill: Mapping[tuple[str, str], str | None]
    usage: Mapping[str, Mapping[str, float]] = field(default_factory=dict)


CASES: dict[str, Case] = {
    # 730 h at 0.096, and each volume at its own rates: gp3 0.08 a GB, 0.005 an IOPS above 3,000 and
    # 40.96 a GiB/s above 125 MiB/s; io2 0.125 a GB, 0.065 an IOPS to 32,000 and 0.0455 above; gp2
    # without a type, 0.10
    "volumes_of_an_instance": Case(
        AWS
        + """
resource "aws_instance" "a" {
  ami           = "ami-1"
  instance_type = "m6i.large"
  root_block_device {
    volume_type = "gp3"
    volume_size = 100
    iops        = 4000
    throughput  = 250
  }
  ebs_block_device {
    device_name = "/dev/sdf"
    volume_type = "io2"
    volume_size = 500
    iops        = 40000
  }
  ebs_block_device {
    device_name = "/dev/sdg"
    volume_size = 20
  }
  ebs_block_device {
    device_name = "/dev/sdh"
    volume_type = "gp3"
    volume_size = 50
    iops        = 3500
  }
}
""",
        {
            ("aws_instance.a", "instance_hours"): "70.08",
            ("aws_instance.a", "root_volume_storage"): "8.00",
            ("aws_instance.a", "root_volume_iops_gp3"): "5.00",
            ("aws_instance.a", "root_volume_throughput_gp3"): "5.00",
            ("aws_instance.a", "data_volumes_io2"): "62.50",
            ("aws_instance.a", "data_volume_iops_io2"): "2080.00",
            ("aws_instance.a", "data_volume_iops_io2_tier2"): "364.00",
            ("aws_instance.a", "data_volumes_gp2"): "2.00",
            ("aws_instance.a", "data_volumes_gp3"): "4.00",
            ("aws_instance.a", "data_volume_iops_gp3"): "2.50",
        },
    ),
    "an_io2_root_volume": Case(
        AWS
        + """
resource "aws_instance" "a" {
  ami           = "ami-1"
  instance_type = "m6i.large"
  root_block_device {
    volume_type = "io2"
    volume_size = 100
    iops        = 1000
  }
}
""",
        {
            ("aws_instance.a", "instance_hours"): "70.08",
            ("aws_instance.a", "root_volume_storage"): "12.50",
            ("aws_instance.a", "root_volume_iops_io2"): "65.00",
        },
    ),
    # Three instances: every volume of the template three times
    "volumes_of_a_group": Case(
        AWS
        + """
resource "aws_launch_template" "t" {
  image_id      = "ami-1"
  instance_type = "m6i.large"
  block_device_mappings {
    device_name = "/dev/xvda"
    ebs {
      volume_type = "gp3"
      volume_size = 30
      throughput  = 225
    }
  }
  block_device_mappings {
    device_name = "/dev/sdf"
    ebs {
      volume_type = "gp3"
      volume_size = 200
      iops        = 5000
    }
  }
}
resource "aws_autoscaling_group" "g" {
  min_size         = 1
  max_size         = 5
  desired_capacity = 3
  launch_template { id = aws_launch_template.t.id }
}
""",
        {
            ("aws_autoscaling_group.g", "instance_hours"): "210.24",
            ("aws_autoscaling_group.g", "root_volumes"): "7.20",
            ("aws_autoscaling_group.g", "data_volumes_gp3"): "48.00",
            ("aws_autoscaling_group.g", "volume_iops_gp3"): "30.00",
            ("aws_autoscaling_group.g", "volume_throughput_gp3"): "12.00",
        },
    ),
    # 2 vCores at 0.152217 and the licence at 0.099966; 100 GB and 30 for the log at 0.115
    "azure_sql_bills_the_log": Case(
        AZURE
        + """
resource "azurerm_mssql_server" "s" {
  name                = "s"
  location            = azurerm_resource_group.g.location
  resource_group_name = azurerm_resource_group.g.name
  version             = "12.0"
}
resource "azurerm_mssql_database" "d" {
  name        = "d"
  server_id   = azurerm_mssql_server.s.id
  sku_name    = "GP_Gen5_2"
  max_size_gb = 100
}
resource "azurerm_mssql_database" "h" {
  name      = "h"
  server_id = azurerm_mssql_server.s.id
  sku_name  = "HS_Gen5_2"
}
resource "azurerm_mssql_elasticpool" "p" {
  name                = "p"
  location            = azurerm_resource_group.g.location
  resource_group_name = azurerm_resource_group.g.name
  server_name         = azurerm_mssql_server.s.name
  max_size_gb         = 100
  sku {
    name     = "BC_Gen5"
    tier     = "BusinessCritical"
    family   = "Gen5"
    capacity = 4
  }
}
""",
        {
            ("azurerm_mssql_database.d", "general_purpose_vcores"): "222.24",
            ("azurerm_mssql_database.d", "general_purpose_licence"): "145.95",
            ("azurerm_mssql_database.d", "general_purpose_storage"): "14.95",
            ("azurerm_mssql_database.h", "hyperscale_vcores"): "266.68",
            ("azurerm_mssql_database.h", "hyperscale_storage"): "2.50",  # 10 GB at least
            ("azurerm_mssql_elasticpool.p", "business_critical_vcores"): "888.95",
            ("azurerm_mssql_elasticpool.p", "business_critical_licence"): "1095.00",
            ("azurerm_mssql_elasticpool.p", "business_critical_storage"): "32.50",
        },
        {"azurerm_mssql_database.h": {"stored_bytes": 2 * GIB}},
    ),
    # Seven rules: the first five together at 0.025 an hour, two at 0.01. No rule, no charge.
    "azure_load_balancer_rules": Case(
        AZURE
        + """
resource "azurerm_lb" "used" {
  name                = "used"
  location            = azurerm_resource_group.g.location
  resource_group_name = azurerm_resource_group.g.name
  sku                 = "Standard"
}
resource "azurerm_lb_rule" "r" {
  count                          = 6
  name                           = "r${count.index}"
  loadbalancer_id                = azurerm_lb.used.id
  protocol                       = "Tcp"
  frontend_port                  = 80 + count.index
  backend_port                   = 80
  frontend_ip_configuration_name = "f"
}
resource "azurerm_lb_outbound_rule" "o" {
  name                    = "o"
  loadbalancer_id         = azurerm_lb.used.id
  protocol                = "All"
  backend_address_pool_id = "p"
}
resource "azurerm_lb" "idle" {
  name                = "idle"
  location            = azurerm_resource_group.g.location
  resource_group_name = azurerm_resource_group.g.name
  sku                 = "Standard"
}
""",
        {
            ("azurerm_lb.used", "included_rules_hours"): "18.25",
            ("azurerm_lb.used", "overage_rules_hours"): "14.60",
        },
        {
            "azurerm_lb.used": {"bytes_processed_per_month": 0},
            "azurerm_lb.idle": {"bytes_processed_per_month": 0},
        },
    ),
    # AKS makes a load balancer with an outbound rule and an address, unless told otherwise
    "aks_pays_for_its_load_balancer": Case(
        AZURE
        + """
resource "azurerm_kubernetes_cluster" "k" {
  name                = "k"
  location            = azurerm_resource_group.g.location
  resource_group_name = azurerm_resource_group.g.name
  dns_prefix          = "k"
  default_node_pool {
    name       = "system"
    vm_size    = "Standard_D2s_v5"
    node_count = 1
  }
}
resource "azurerm_kubernetes_cluster" "routed" {
  name                = "routed"
  location            = azurerm_resource_group.g.location
  resource_group_name = azurerm_resource_group.g.name
  dns_prefix          = "r"
  default_node_pool {
    name       = "system"
    vm_size    = "Standard_D2s_v5"
    node_count = 1
  }
  network_profile {
    network_plugin = "azure"
    outbound_type  = "userDefinedRouting"
  }
}
""",
        {
            ("azurerm_kubernetes_cluster.k", "default_pool_vm_hours"): "70.08",
            ("azurerm_kubernetes_cluster.k", "node_os_disk_months"): "19.71",
            ("azurerm_kubernetes_cluster.k", "aks_outbound_address"): "3.65",
            ("azurerm_kubernetes_cluster.k", "aks_load_balancer"): "18.25",
            ("azurerm_kubernetes_cluster.routed", "default_pool_vm_hours"): "70.08",
            ("azurerm_kubernetes_cluster.routed", "node_os_disk_months"): "19.71",
        },
    ),
    # 100 million messages of 2 KB: 0.30 a million, and 0.017 a GB. Nothing is free.
    "sns_fifo_topic": Case(
        AWS
        + """
resource "aws_sns_topic" "f" {
  name       = "f.fifo"
  fifo_topic = true
}
""",
        {
            ("aws_sns_topic.f", "fifo_publish_requests"): "30.00",
            ("aws_sns_topic.f", "fifo_publish_data"): "3.24",
        },
        {"aws_sns_topic.f": {"publishes_per_month": 1e8, "received_bytes_per_month": 1e8 * 2048}},
    ),
}


@pytest.fixture(scope="module")
def engine(tmp_path_factory: pytest.TempPathFactory) -> EstimateEngine:
    rows = [PriceRow.model_validate(json.loads(x)) for x in ROWS.read_text("utf-8").splitlines()]
    return EstimateEngine(catalog(), price_source(tmp_path_factory.mktemp("prices"), rows))


@pytest.mark.parametrize("case", [pytest.param(c, id=n) for n, c in CASES.items()])
def test_each_charge_matches_the_hand_calculation(
    engine: EstimateEngine, case: Case, tmp_path: Path
) -> None:
    (tmp_path / "main.tf").write_text(case.code, encoding="utf-8")
    graph = build_graph(parse_stack(tmp_path, ParseOptions()), catalog())
    usage = {address: dict(figures) for address, figures in case.usage.items()}
    estimate = engine.estimate(graph, usage, PricingAdjustments())
    found = {
        (i.address, i.component_id): None if i.monthly_usd is None else round(i.monthly_usd, 2)
        for i in estimate.line_items
        if i.monthly_usd != 0
    }
    assert found == {k: None if v is None else Decimal(v) for k, v in case.bill.items()}
