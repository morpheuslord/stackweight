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
