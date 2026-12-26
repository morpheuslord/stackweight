"""A platform of 20 services side by side, each with a balancer, a group that scales and a database.

About 200 parts: the large example of the web app and of the time budgets.
"""

from __future__ import annotations

from pathlib import Path
from typing import Final

__all__ = ["DAY", "SERVICES", "platform"]

SERVICES: Final = (
    "accounts", "adverts", "basket", "catalog", "chat", "checkout", "delivery", "feed", "images",
    "invoices", "likes", "login", "media", "offers", "orders", "payments", "photos", "ratings",
    "search", "stock",
)  # fmt: skip

DAY: Final = "{kind: day, peak: 3, trough: 0.2, peak_hour: 20}"

_HEAD: Final = """
provider "aws" { region = "us-east-1" }
resource "aws_vpc" "main" { cidr_block = "10.0.0.0/16" }
resource "aws_subnet" "a" {
  vpc_id            = aws_vpc.main.id
  cidr_block        = "10.0.1.0/24"
  availability_zone = "us-east-1a"
}
resource "aws_subnet" "b" {
  vpc_id            = aws_vpc.main.id
  cidr_block        = "10.0.2.0/24"
  availability_zone = "us-east-1b"
}
"""
_SERVICE: Final = """
resource "aws_lb" "{name}" {{
  name               = "{name}"
  load_balancer_type = "application"
  subnets            = [aws_subnet.a.id, aws_subnet.b.id]
}}
resource "aws_lb_target_group" "{name}" {{
  name                 = "{name}"
  port                 = 8080
  protocol             = "HTTP"
  vpc_id               = aws_vpc.main.id
  deregistration_delay = 120
}}
resource "aws_lb_listener" "{name}" {{
  load_balancer_arn = aws_lb.{name}.arn
  port              = 80
  default_action {{
    type             = "forward"
    target_group_arn = aws_lb_target_group.{name}.arn
  }}
}}
resource "aws_launch_template" "{name}" {{
  image_id      = "ami-0123456789abcdef0"
  instance_type = "m5.large"
}}
resource "aws_autoscaling_group" "{name}" {{
  name                = "{name}"
  min_size            = {least}
  max_size            = {most}
  desired_capacity    = {least}
  vpc_zone_identifier = [aws_subnet.a.id, aws_subnet.b.id]
  target_group_arns   = [aws_lb_target_group.{name}.arn]
  launch_template {{ id = aws_launch_template.{name}.id }}
}}
resource "aws_autoscaling_policy" "{name}" {{
  name                   = "{name}-cpu"
  autoscaling_group_name = aws_autoscaling_group.{name}.name
  policy_type            = "TargetTrackingScaling"
  target_tracking_configuration {{
    target_value = 60
    predefined_metric_specification {{ predefined_metric_type = "ASGAverageCPUUtilization" }}
  }}
}}
resource "aws_db_instance" "{name}" {{
  engine            = "postgres"
  instance_class    = "db.m5.large"
  allocated_storage = 100
  storage_type      = "gp3"
}}
resource "aws_sqs_queue" "{name}" {{ name = "{name}" }}
"""
_ACTION: Final = """
  use_{name}:
    rate: drivers.users * drivers.calls_per_user * {weight}
    request:
      path: [aws_lb.{name}]
      at: aws_autoscaling_group.{name}
      body: 1KB
      reply: 4KB
      steps:
        - {{do: compute, time: 40ms, label: Do the work}}
        - {{do: compute, to: aws_db_instance.{name}, time: 3ms, label: Queries}}
"""


def platform(folder: Path, services: int = len(SERVICES), profile: str = DAY) -> str:
    """Write the stack with so many of its services and return its load."""
    code, actions = _HEAD, ""
    for n, name in enumerate(SERVICES[:services]):
        code += _SERVICE.format(name=name, least=2 + n % 3, most=(6, 9, 14, 40)[n % 4])
        actions += _ACTION.format(name=name, weight=(1, 2, 3, 7, 5)[n % 5])
    (folder / "main.tf").write_text(code, encoding="utf-8")
    return (
        "# What people do on a platform of 20 services. Test data, not a measured app.\n"
        "version: 1\n\ndrivers:\n  users: {kind: count, value: 200000, unit: users}\n"
        "  calls_per_user: {kind: rate, value: 12, per: users, every: day}\n"
        f"  peak_factor: {{kind: count, value: 3}}\n\nactions:{actions}\n"
        f"load_profile: {profile}\n"
    )
