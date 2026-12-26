"""Disks that grow by themselves, against the examples of the pages that describe them."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from support.estimating import MemoryPrices, resource

from stackweight.catalog import Catalog
from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.engine import EstimateEngine
from stackweight.estimate.model import LineItem
from stackweight.estimate.storage_growth import Disk, disk_of, grown_disks, grown_to
from stackweight.graph.build import build_graph
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack

GIB = 1024.0**3
DATABASE = """
resource "aws_db_instance" "main" {
  engine                = "postgres"
  instance_class        = "db.m6i.large"
  allocated_storage     = 100
  max_allocated_storage = 1000
  storage_type          = "gp3"
}
"""
KAFKA = """
resource "aws_msk_cluster" "main" {
  cluster_name           = "main"
  kafka_version          = "3.8.x"
  number_of_broker_nodes = 3
  broker_node_group_info {
    instance_type   = "kafka.m7g.large"
    client_subnets  = ["subnet-1", "subnet-2", "subnet-3"]
    security_groups = ["sg-1"]
    storage_info {
      ebs_storage_info {
        volume_size = 1000
      }
    }
  }
}
resource "aws_appautoscaling_target" "disks" {
  min_capacity       = 1
  max_capacity       = 4000
  resource_id        = aws_msk_cluster.main.arn
  scalable_dimension = "kafka:broker-storage:VolumeSize"
  service_namespace  = "kafka"
}
resource "aws_appautoscaling_policy" "disks" {
  name               = "disks"
  policy_type        = "TargetTrackingScaling"
  resource_id        = aws_msk_cluster.main.arn
  scalable_dimension = aws_appautoscaling_target.disks.scalable_dimension
  service_namespace  = aws_appautoscaling_target.disks.service_namespace
  target_tracking_scaling_policy_configuration {
    target_value = 60
    predefined_metric_specification {
      predefined_metric_type = "KafkaBrokerStorageUtilization"
    }
  }
}
"""


def items_of(folder: Path, code: str, address: str, stored: float) -> dict[str, LineItem]:
    """Return the line items of a resource that stores so many GiB, by their id."""
    text = 'provider "aws" {\n  region = "us-east-1"\n}\n' + code
    (folder / "main.tf").write_text(text, encoding="utf-8")
    catalog = Catalog.load_builtin()
    graph = build_graph(parse_stack(folder, ParseOptions()), catalog)
    usage = {address: {"stored_bytes": stored * GIB}} if stored else {}
    found = EstimateEngine(catalog, MemoryPrices()).estimate(graph, usage, PricingAdjustments())
    return {i.component_id: i for i in found.line_items if i.address == address}


def disk(kind: str, **attrs: Any) -> Disk:
    found = disk_of(resource(f"{kind}.main", attrs=attrs))
    assert found is not None
    return found


@pytest.mark.parametrize(
    ("size", "stored", "most", "expected"),
    [(100, 89, 1000, 100), (100, 90, 1000, 110), (20, 19, 1000, 30), (1000, 5000, 1200, 1200)],
)
def test_a_disk_of_rds_grows_by_a_tenth_or_ten(
    size: float, stored: float, most: float, expected: float
) -> None:
    found = disk("aws_db_instance", allocated_storage=size, max_allocated_storage=most)
    assert grown_to(found, stored) == expected


@pytest.mark.parametrize(
    ("size", "stored", "expected"),
    [
        # 128 GiB have 25.6 left at the threshold, as in the page's own example.
        (128, 102, 128),
        (128, 103, 256),
        # From 320 GiB on 64 are less than a fifth.
        (512, 447, 512),
        (512, 449, 1024),
        (1024, 961, 2048),
        # The server would have to stop to reach 4 TiB, and grows by itself again from 8 on.
        (2048, 2040, 2048),
        (4096, 4090, 4096),
        (8192, 8130, 16_384),
        (32, 1000, 2048),
    ],
)
def test_a_disk_of_postgresql_on_azure_doubles(size: float, stored: float, expected: float) -> None:
    attrs = {"storage_mb": size * 1024, "auto_grow_enabled": True}
    assert grown_to(disk("azurerm_postgresql_flexible_server", **attrs), stored) == expected


@pytest.mark.parametrize(
    ("size", "stored", "expected"),
    [
        # Both examples of the page: 20 GB with less than 2 free, 1,000 with more than 990 used.
        (20, 18, 20),
        (20, 18.1, 25),
        (1000, 990, 1000),
        (1000, 991, 1050),
        # 95, 100, then a twentieth: 105, 111 (5.25 rounded up), 117, 123, 130, 137, 144.
        (90, 130, 144),
    ],
)
def test_a_disk_of_mysql_on_azure(size: float, stored: float, expected: float) -> None:
    attrs = {"sku_name": "GP_Standard_D2ds_v4", "storage": [{"size_gb": size}]}
    assert grown_to(disk("azurerm_mysql_flexible_server", **attrs), stored) == expected


@pytest.mark.parametrize(
    ("given", "stored", "expected"),
    [
        # 5 + 100 / 25 are 9 GB: with less than that free, 9 more.
        ({"disk_size": 100}, 91, 100),
        ({"disk_size": 100}, 91.5, 109),
        # 25 at the most, from 500 GB on.
        ({"disk_size": 1000}, 976, 1025),
        ({"disk_size": 1000, "disk_autoresize_limit": 1010}, 5000, 1010),
        # The page's example: 66 GB of a Hyperdisk have a threshold of 5; 15% are 9.9, so 9.
        ({"disk_size": 66, "disk_type": "HYPERDISK_BALANCED"}, 61, 66),
        ({"disk_size": 66, "disk_type": "HYPERDISK_BALANCED"}, 62, 75),
        ({"disk_size": 66, "tier": "db-c4a-highmem-4"}, 62, 75),
        ({"disk_size": 3050, "tier": "db-g1-small"}, 5000, 3054),
    ],
)
def test_a_disk_of_cloud_sql(given: dict[str, Any], stored: float, expected: float) -> None:
    assert grown_to(disk("google_sql_database_instance", settings=[given]), stored) == expected


@pytest.mark.parametrize(
    ("kind", "attrs"),
    [
        ("aws_db_instance", {"allocated_storage": 100}),
        ("azurerm_postgresql_flexible_server", {"storage_mb": 32768}),
        ("azurerm_postgresql_flexible_server",
         {"storage_mb": 32768, "auto_grow_enabled": True, "storage_type": "PremiumV2_LRS"}),
        ("azurerm_mysql_flexible_server", {"storage": [{"auto_grow_enabled": False}]}),
        ("google_sql_database_instance", {"settings": [{"disk_autoresize": False}]}),
        ("google_sql_database_instance", {}),
        ("aws_instance", {}),
    ],
)  # fmt: skip
def test_a_disk_that_does_not_grow(kind: str, attrs: dict[str, Any]) -> None:
    assert disk_of(resource(f"{kind}.main", attrs=attrs)) is None


@pytest.mark.follows("aws_db_instance: storage")
def test_a_database_pays_for_the_storage_it_grew_to(tmp_path: Path) -> None:
    address = "aws_db_instance.main"
    assert items_of(tmp_path, DATABASE, address, 0)["storage"].quantity == 100
    assert items_of(tmp_path, DATABASE, address, 80)["storage"].quantity == 100
    # 100, 110, 121, 134, 148, 163, 180, 198, 218, 240: 200 GiB are under nine tenths of 240.
    grown = items_of(tmp_path, DATABASE, address, 200)["storage"]
    assert grown.quantity == 240
    fixed = DATABASE.replace("max_allocated_storage = 1000", "")
    assert items_of(tmp_path, fixed, address, 200)["storage"].quantity == 100


@pytest.mark.follows("aws_msk_cluster: broker storage")
def test_brokers_pay_for_the_volumes_they_grew_to(tmp_path: Path) -> None:
    address = "aws_msk_cluster.main"
    # 2,100 GiB on three brokers are 700 each, 60% of 1,167: 1,000, 1,100, then 1,210.
    assert items_of(tmp_path, KAFKA, address, 2100)["broker_storage"].quantity == 3630
    assert items_of(tmp_path, KAFKA, address, 1500)["broker_storage"].quantity == 3000


FORMATS = {
    "aws_db_instance": {
        "template.yaml": """
AWSTemplateFormatVersion: "2010-09-09"
Resources:
  Main:
    Type: AWS::RDS::DBInstance
    Properties:
      Engine: postgres
      DBInstanceClass: db.m6i.large
      AllocatedStorage: "100"
      MaxAllocatedStorage: 1000
      StorageType: gp3
""",
        "site.yml": """
- hosts: localhost
  connection: local
  tasks:
    - amazon.aws.rds_instance:
        db_instance_identifier: main
        engine: postgres
        db_instance_class: db.m6i.large
        allocated_storage: 100
        max_allocated_storage: 1000
        storage_type: gp3
""",
        "main.tf": DATABASE,
    },
    "azurerm_postgresql_flexible_server": {
        "main.tf": """
resource "azurerm_postgresql_flexible_server" "main" {
  name              = "main"
  location          = "westeurope"
  sku_name          = "GP_Standard_D2ds_v4"
  storage_mb        = 131072
  auto_grow_enabled = true
}
""",
        "main.bicep": """
resource main 'Microsoft.DBforPostgreSQL/flexibleServers@2024-08-01' = {
  name: 'main'
  location: 'westeurope'
  sku: { name: 'Standard_D2ds_v4', tier: 'GeneralPurpose' }
  properties: { storage: { storageSizeGB: 128, autoGrow: 'Enabled' } }
}
""",
    },
    "azurerm_mysql_flexible_server": {
        "main.tf": """
resource "azurerm_mysql_flexible_server" "main" {
  name     = "main"
  location = "westeurope"
  sku_name = "GP_Standard_D2ds_v4"
  storage {
    size_gb = 90
  }
}
""",
        "main.bicep": """
resource main 'Microsoft.DBforMySQL/flexibleServers@2023-12-30' = {
  name: 'main'
  location: 'westeurope'
  sku: { name: 'Standard_D2ds_v4', tier: 'GeneralPurpose' }
  properties: { storage: { storageSizeGB: 90, autoGrow: 'Enabled' } }
}
""",
        "site.yml": """
- hosts: localhost
  connection: local
  tasks:
    - azure.azcollection.azure_rm_mysqlflexibleserver:
        resource_group: shop
        name: main
        location: westeurope
        sku: {name: Standard_D2ds_v4, tier: GeneralPurpose}
        storage: {storage_size_gb: 90, auto_grow: Enabled}
""",
    },
    "google_sql_database_instance": {
        "main.tf": """
resource "google_sql_database_instance" "main" {
  name             = "main"
  region           = "europe-west1"
  database_version = "POSTGRES_17"
  settings {
    tier      = "db-custom-2-7680"
    edition   = "ENTERPRISE"
    disk_size = 100
  }
}
""",
    },
}
GROWN = {
    "aws_db_instance": 240,
    "azurerm_postgresql_flexible_server": 256 * 1024,
    "azurerm_mysql_flexible_server": [{"size_gb": 217}],
    "google_sql_database_instance": [{"disk_size": 216}],
}
"""With 200 GiB on each, worked out by hand from the steps of its page."""


@pytest.mark.follows("azurerm_postgresql_flexible_server: storage that grows")
@pytest.mark.follows("azurerm_mysql_flexible_server: storage that grows")
@pytest.mark.follows("google_sql_database_instance: storage that grows")
@pytest.mark.parametrize(("kind", "name"), [(k, n) for k, all_ in FORMATS.items() for n in all_])
def test_every_format_says_how_far_a_disk_may_grow(tmp_path: Path, kind: str, name: str) -> None:
    (tmp_path / name).write_text(FORMATS[kind][name], encoding="utf-8")
    graph = build_graph(parse_stack(tmp_path, ParseOptions()), Catalog.load_builtin())
    (address,) = [a for a, r in graph.resources.items() if r.type == kind]
    (grown,) = grown_disks(graph, {address: {"stored_bytes": 200 * GIB}}).values()
    expected = GROWN[kind]
    found = next(v.value for v in grown.attributes.values() if "it grew from" in (v.reason or ""))
    if isinstance(expected, list):
        assert isinstance(found, list)
        assert expected[0].items() <= found[0].items()  # type: ignore[union-attr]
    else:
        assert found == expected
