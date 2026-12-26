"""Disks that grow by themselves, against the examples of the pages that describe them."""

from __future__ import annotations

from pathlib import Path

import pytest
from support.estimating import MemoryPrices

from stackweight.catalog import Catalog
from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.engine import EstimateEngine
from stackweight.estimate.model import LineItem
from stackweight.estimate.storage_growth import grown_disks, grown_to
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


OTHERS = {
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
}


def items_of(folder: Path, code: str, address: str, stored: float) -> dict[str, LineItem]:
    """Return the line items of a resource that stores so many GiB, by their id."""
    text = 'provider "aws" {\n  region = "us-east-1"\n}\n' + code
    (folder / "main.tf").write_text(text, encoding="utf-8")
    catalog = Catalog.load_builtin()
    graph = build_graph(parse_stack(folder, ParseOptions()), catalog)
    usage = {address: {"stored_bytes": stored * GIB}} if stored else {}
    found = EstimateEngine(catalog, MemoryPrices()).estimate(graph, usage, PricingAdjustments())
    return {i.component_id: i for i in found.line_items if i.address == address}


@pytest.mark.parametrize(
    ("size", "stored", "full", "most", "expected"),
    [
        (100, 89, 0.9, 1000, 100),
        (100, 90, 0.9, 1000, 110),
        (20, 19, 0.9, 1000, 30),
        # 1,000 GiB grow by 100, as in the page on Kafka.
        (1000, 600, 0.6, 16_384, 1100),
        (1000, 5000, 0.9, 1200, 1200),
    ],
)
def test_a_disk_grows_by_a_tenth_or_ten(
    size: float, stored: float, full: float, most: float, expected: float
) -> None:
    assert grown_to(size, stored, full, most) == expected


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


@pytest.mark.parametrize("name", OTHERS)
def test_every_format_says_how_far_a_disk_may_grow(tmp_path: Path, name: str) -> None:
    (tmp_path / name).write_text(OTHERS[name], encoding="utf-8")
    graph = build_graph(parse_stack(tmp_path, ParseOptions()), Catalog.load_builtin())
    (address,) = [a for a, r in graph.resources.items() if r.type == "aws_db_instance"]
    grown = grown_disks(graph, {address: {"stored_bytes": 200 * GIB}})
    assert grown[address].attributes["allocated_storage"].value == 240
