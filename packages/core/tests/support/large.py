"""Large inputs for the time budgets and ``tools/measure_speed.py``."""

from __future__ import annotations

import gc
import random
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

from stackweight.collector import collect_rarely
from stackweight.models.parsed_stack import ParsedStack
from stackweight.pricing.fetchers.base import PriceRow
from stackweight.pricing.snapshot_file import write_snapshot
from support.synthetic_stack import synthetic_stack

ROOT_MODULE = """
terraform { required_providers { aws = { source = "hashicorp/aws" } } }
provider "aws" { region = var.region }
variable "region" { default = "eu-west-1" }
locals {
  tags = { env = "prod", team = "core" }
  azs  = ["${var.region}a", "${var.region}b", "${var.region}c"]
}
resource "aws_vpc" "main" {
  cidr_block = "10.0.0.0/8"
  tags       = local.tags
}
resource "aws_subnet" "s" {
  count             = 3
  vpc_id            = aws_vpc.main.id
  cidr_block        = cidrsubnet(aws_vpc.main.cidr_block, 8, count.index)
  availability_zone = local.azs[count.index]
}
"""
SERVICE_CALL = """
module "svc{n}" {{
  source  = "./service"
  name    = "svc{n}"
  subnets = aws_subnet.s[*].id
  tags    = merge(local.tags, {{ svc = "{n}" }})
}}
"""
SERVICE_MODULE = """
variable "name" {}
variable "subnets" {}
variable "tags" { type = map(string) }
resource "aws_security_group" "sg" {
  name = "${var.name}-sg"
  tags = var.tags
  ingress {
    from_port   = 443
    to_port     = 443
    protocol    = "tcp"
    cidr_blocks = ["10.0.0.0/8"]
  }
}
resource "aws_instance" "i" {
  count                  = 6
  ami                    = "ami-123"
  instance_type          = "m5.large"
  subnet_id              = var.subnets[count.index % 3]
  vpc_security_group_ids = [aws_security_group.sg.id]
  tags                   = merge(var.tags, { Name = "${var.name}-${count.index}" })
  root_block_device {
    volume_size = 50
    volume_type = "gp3"
  }
}
resource "aws_sqs_queue" "q" { name = var.name }
resource "aws_iam_role" "r" {
  name = var.name
  assume_role_policy = jsonencode({ Version = "2012-10-17", Statement = [{ Effect = "Allow",
    Action = "sts:AssumeRole", Principal = { Service = "ec2.amazonaws.com" } }] })
}
resource "aws_iam_role_policy" "p" {
  role = aws_iam_role.r.id
  policy = jsonencode({ Version = "2012-10-17", Statement = [{ Effect = "Allow",
    Action = ["sqs:*"], Resource = aws_sqs_queue.q.arn }] })
}
"""
PER_SERVICE = 10
WRITTEN_OUT = """
resource "aws_instance" "one{n}" {{
  ami           = "ami-{n}"
  instance_type = "t3.micro"
  subnet_id     = aws_subnet.s[{subnet}].id
  tags          = merge(local.tags, {{ Name = "one-{n}" }})
}}
"""


@contextmanager
def collecting_rarely() -> Iterator[None]:
    """Run the cycle collector as the command line and the workers do, and undo it after."""
    thresholds = gc.get_threshold()
    collect_rarely()
    try:
        yield
    finally:
        gc.set_threshold(*thresholds)
        gc.unfreeze()


def large_stack(resources: int) -> ParsedStack:
    """Return the synthetic stack with copies of its resources that only cost money."""
    stack = synthetic_stack()
    items = list(stack.resources)
    for n in range(1, resources // len(stack.resources)):
        items += [
            r.model_copy(update={"address": r.address.replace(".", f".p{n}_", 1)})
            for r in stack.resources
        ]
    return stack.model_copy(update={"resources": items})


def write_terraform(folder: Path, resources: int) -> int:
    """Write a stack, half of it in module calls and half written out; return its resources."""
    services = resources // 2 // PER_SERVICE
    alone = resources // 2
    (folder / "service").mkdir(parents=True)
    (folder / "service" / "main.tf").write_text(SERVICE_MODULE)
    calls = "".join(SERVICE_CALL.format(n=n) for n in range(services))
    (folder / "main.tf").write_text(ROOT_MODULE + calls)
    for first in range(0, alone, 250):
        blocks = (
            WRITTEN_OUT.format(n=n, subnet=n % 3) for n in range(first, min(first + 250, alone))
        )
        (folder / f"machines{first}.tf").write_text("".join(blocks))
    return 4 + services * PER_SERVICE + alone


def write_prices(path: Path, rows: int) -> None:
    """Write a snapshot of made-up machine prices shaped like a region's EC2 price list."""
    pick = random.Random(rows)

    def made() -> list[PriceRow]:
        return [
            PriceRow(
                provider="aws",
                service="AmazonEC2",
                sku=f"{n:016X}.JRTCKXETXF",
                region="eu-west-1",
                unit="Hrs",
                usd_per_unit=Decimal(pick.randrange(1, 10**6)) / 10**5,
                term="on_demand",
                effective_from=datetime(2026, 12, 1, tzinfo=UTC).date(),
                attributes={
                    "instanceType": f"m{pick.randrange(1, 9)}.{pick.randrange(1, 49)}xlarge",
                    "operatingSystem": pick.choice(["Linux", "Windows", "RHEL", "SUSE"]),
                    "tenancy": pick.choice(["Shared", "Dedicated", "Host"]),
                    "usagetype": f"EU-BoxUsage:{n}",
                    "vcpu": str(pick.randrange(1, 193)),
                    **{f"attribute{k}": f"value {pick.randrange(20)}" for k in range(16)},
                },
            )
            for n in range(rows)
        ]

    write_snapshot(made(), path, provider="aws", source="made-up")


def quickest[T](once: Callable[[], T], runs: int = 3) -> tuple[float, T]:
    """Return the least processor time of a few runs, and the last run's result.

    The least of a few, so a busy machine does not fail a budget by itself.
    """
    best = float("inf")
    for _ in range(runs):
        started = time.process_time()
        found = once()
        best = min(best, time.process_time() - started)
    return best, found
