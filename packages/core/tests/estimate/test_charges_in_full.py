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
    # The example of the pricing page: records of 35 KB are two units of 25 KB each. Keeping the
    # data past a day is 0.02 for each shard hour, and past a week 0.023 a GB more.
    # Nobody says how much is read, so one reader takes the 100 GB of d, at 0.04 each.
    "kinesis_units_and_retention": Case(
        AWS
        + """
resource "aws_kinesis_stream" "s" {
  name             = "s"
  shard_count      = 4
  retention_period = 200
}
resource "aws_kinesis_stream" "d" {
  name             = "d"
  retention_period = 48
  stream_mode_details { stream_mode = "ON_DEMAND" }
}
""",
        {
            ("aws_kinesis_stream.s", "shard_hours"): "43.80",
            ("aws_kinesis_stream.s", "payload_units"): "7.50",
            ("aws_kinesis_stream.s", "extended_retention"): "58.40",
            ("aws_kinesis_stream.s", "long_term_retention"): "2.30",
            ("aws_kinesis_stream.d", "data_out"): "4.00",
            ("aws_kinesis_stream.d", "stream_hours"): "29.20",
            ("aws_kinesis_stream.d", "data_in"): "8.01",  # 104.9 KB each, billed as 105
            ("aws_kinesis_stream.d", "on_demand_retention"): "1.00",
        },
        {
            "aws_kinesis_stream.s": {
                "messages_per_month": 267.84e6,
                "received_bytes_per_month": 267.84e6 * 35 * 1024,
                "retained_bytes": 100 * GIB,
            },
            "aws_kinesis_stream.d": {
                "messages_per_month": 1e6,
                "received_bytes_per_month": 100 * GIB,
                "retained_bytes": 10 * GIB,
            },
        },
    ),
    # Records of 12 KB are billed as 15 KB: 1430.51 GB at 0.029
    "firehose_rounds_each_record": Case(
        AWS
        + """
resource "aws_kinesis_firehose_delivery_stream" "f" {
  name        = "f"
  destination = "extended_s3"
}
""",
        {("aws_kinesis_firehose_delivery_stream.f", "data_ingested"): "41.48"},
        {
            "aws_kinesis_firehose_delivery_stream.f": {
                "messages_per_month": 1e8,
                "received_bytes_per_month": 1e8 * 12 * 1024,
            }
        },
    ),
    # 100 MiB/s, of which 200 GB of data earn 10: 90 at 6.00. A figure of nothing takes nothing off,
    # and more data than the throughput needs makes it free.
    "efs_throughput_above_what_the_data_earns": Case(
        AWS
        + """
resource "aws_efs_file_system" "f" {
  throughput_mode                 = "provisioned"
  provisioned_throughput_in_mibps = 100
}
resource "aws_efs_file_system" "big" {
  throughput_mode                 = "provisioned"
  provisioned_throughput_in_mibps = 10
}
""",
        {
            ("aws_efs_file_system.f", "standard_storage"): "60.00",
            ("aws_efs_file_system.f", "provisioned_throughput"): "540.00",
            ("aws_efs_file_system.big", "standard_storage"): "300.00",
        },
        {
            "aws_efs_file_system.f": {"stored_bytes": 200 * GIB},
            "aws_efs_file_system.big": {"stored_bytes": 1000 * GIB},
        },
    ),
    # Two nodes each. io1: 0.169 a GB and 0.088 an IOPS. gp3 of 100 GB: 3,000 IOPS and 125 MiB/s are
    # included; of 2,000 GB: 6,000 and 250. Above: 0.008 and 0.064.
    "opensearch_volumes": Case(
        AWS
        + """
resource "aws_opensearch_domain" "io" {
  domain_name = "io"
  cluster_config {
    instance_type  = "m7g.large.search"
    instance_count = 2
  }
  ebs_options {
    ebs_enabled = true
    volume_type = "io1"
    volume_size = 100
    iops        = 1000
  }
}
resource "aws_opensearch_domain" "small" {
  domain_name = "small"
  cluster_config {
    instance_type  = "m7g.large.search"
    instance_count = 2
  }
  ebs_options {
    ebs_enabled = true
    volume_type = "gp3"
    volume_size = 100
    iops        = 4000
    throughput  = 225
  }
}
resource "aws_opensearch_domain" "large" {
  domain_name = "large"
  cluster_config {
    instance_type  = "m7g.large.search"
    instance_count = 2
  }
  ebs_options {
    ebs_enabled = true
    volume_type = "gp3"
    volume_size = 2000
    iops        = 7000
    throughput  = 350
  }
}
""",
        {
            ("aws_opensearch_domain.io", "data_node_hours"): "197.10",
            ("aws_opensearch_domain.io", "storage"): "33.80",
            ("aws_opensearch_domain.io", "provisioned_iops"): "176.00",
            ("aws_opensearch_domain.small", "data_node_hours"): "197.10",
            ("aws_opensearch_domain.small", "storage"): "24.40",
            ("aws_opensearch_domain.small", "gp3_extra_iops"): "16.00",
            ("aws_opensearch_domain.small", "gp3_extra_throughput"): "12.80",
            ("aws_opensearch_domain.large", "data_node_hours"): "197.10",
            ("aws_opensearch_domain.large", "storage"): "488.00",
            ("aws_opensearch_domain.large", "gp3_extra_iops"): "16.00",
            ("aws_opensearch_domain.large", "gp3_extra_throughput"): "12.80",
        },
    ),
    # 1,000 GB at 0.23, 32 MB/s at 4.50, and the 2,000 IOPS above 3 a GB at 0.024
    "fsx_windows_iops": Case(
        AWS
        + """
resource "aws_fsx_windows_file_system" "f" {
  storage_capacity    = 1000
  throughput_capacity = 32
  deployment_type     = "MULTI_AZ_1"
  subnet_ids          = ["subnet-1", "subnet-2"]
  disk_iops_configuration {
    mode = "USER_PROVISIONED"
    iops = 5000
  }
}
""",
        {
            ("aws_fsx_windows_file_system.f", "storage"): "230.00",
            ("aws_fsx_windows_file_system.f", "throughput"): "144.00",
            ("aws_fsx_windows_file_system.f", "extra_iops"): "48.00",
        },
    ),
    # Ten tasks: two at least on demand, and one of each four after them: 4 at the full price. The
    # rest runs on Spot, which has no list price.
    "fargate_spot_and_addresses": Case(
        AWS
        + """
resource "aws_ecs_cluster" "c" { name = "c" }
resource "aws_ecs_task_definition" "t" {
  family                   = "t"
  cpu                      = "1024"
  memory                   = "2048"
  network_mode             = "awsvpc"
  requires_compatibilities = ["FARGATE"]
  container_definitions    = "[]"
}
resource "aws_ecs_service" "mixed" {
  name            = "mixed"
  cluster         = aws_ecs_cluster.c.id
  task_definition = aws_ecs_task_definition.t.arn
  desired_count   = 10
  capacity_provider_strategy {
    capacity_provider = "FARGATE"
    base              = 2
    weight            = 1
  }
  capacity_provider_strategy {
    capacity_provider = "FARGATE_SPOT"
    weight            = 3
  }
  network_configuration {
    subnets          = ["subnet-1"]
    assign_public_ip = true
  }
}
resource "aws_ecs_service" "spot" {
  name            = "spot"
  cluster         = aws_ecs_cluster.c.id
  task_definition = aws_ecs_task_definition.t.arn
  desired_count   = 2
  capacity_provider_strategy {
    capacity_provider = "FARGATE_SPOT"
    weight            = 1
  }
}
""",
        {
            ("aws_ecs_service.mixed", "fargate_vcpu"): "118.20",
            ("aws_ecs_service.mixed", "fargate_memory"): "25.96",
            ("aws_ecs_service.mixed", "fargate_spot"): None,
            ("aws_ecs_service.mixed", "task_addresses"): "36.50",
            ("aws_ecs_service.spot", "fargate_spot"): None,
        },
    ),
    # A database that opted out is upgraded at the end of standard support, and pays nothing for it
    "rds_without_extended_support": Case(
        AWS
        + """
resource "aws_db_instance" "in" {
  engine            = "postgres"
  engine_version    = "12.19"
  instance_class    = "db.m6i.large"
  storage_type      = "gp3"
  allocated_storage = 100
}
resource "aws_db_instance" "out" {
  engine                   = "postgres"
  engine_version           = "12.19"
  instance_class           = "db.m6i.large"
  storage_type             = "gp3"
  allocated_storage        = 100
  engine_lifecycle_support = "open-source-rds-extended-support-disabled"
}
""",
        {
            ("aws_db_instance.in", "instance_hours"): "129.94",
            ("aws_db_instance.in", "storage"): "11.50",
            ("aws_db_instance.in", "extended_support_vcpu_hours"): "146.00",
            ("aws_db_instance.out", "instance_hours"): "129.94",
            ("aws_db_instance.out", "storage"): "11.50",
        },
    ),
    # 730 h at 0.407. The 2 dollars an hour for the region are said, not added.
    "dedicated_instances_name_the_region_fee": Case(
        AWS
        + """
resource "aws_instance" "d" {
  ami           = "ami-1"
  instance_type = "m5.2xlarge"
  tenancy       = "dedicated"
  root_block_device {
    volume_type = "gp3"
    volume_size = 50
  }
}
""",
        {
            ("aws_instance.d", "instance_hours"): "297.11",
            ("aws_instance.d", "dedicated_region_fee"): None,
            ("aws_instance.d", "root_volume_storage"): "4.00",
        },
    ),
    # 0.188 an hour with Windows, 0.096 without
    "windows_images_by_the_name_they_are_looked_up_by": Case(
        AWS
        + """
data "aws_ami" "w" {
  most_recent = true
  owners      = ["amazon"]
  filter {
    name   = "name"
    values = ["Windows_Server-2022-English-Full-Base-*"]
  }
}
data "aws_ami" "u" {
  most_recent = true
  filter {
    name   = "name"
    values = ["ubuntu/images/hvm-ssd-gp3/ubuntu-noble-24.04-amd64-server-*"]
  }
}
data "aws_ssm_parameter" "w" {
  name = "/aws/service/ami-windows-latest/Windows_Server-2022-English-Full-Base"
}
resource "aws_instance" "ami" {
  ami           = data.aws_ami.w.id
  instance_type = "m6i.large"
  root_block_device { volume_size = 30 }
}
resource "aws_instance" "ssm" {
  ami           = data.aws_ssm_parameter.w.value
  instance_type = "m6i.large"
  root_block_device { volume_size = 30 }
}
resource "aws_instance" "linux" {
  ami           = data.aws_ami.u.id
  instance_type = "m6i.large"
  root_block_device { volume_size = 30 }
}
""",
        {
            ("aws_instance.ami", "instance_hours"): "137.24",
            ("aws_instance.ami", "root_volume_storage"): "2.40",
            ("aws_instance.ssm", "instance_hours"): "137.24",
            ("aws_instance.ssm", "root_volume_storage"): "2.40",
            ("aws_instance.linux", "instance_hours"): "70.08",
            ("aws_instance.linux", "root_volume_storage"): "2.40",
        },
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
