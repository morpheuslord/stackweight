"""Small stacks with two groups behind one balancer, and requests played one by one through them."""

from __future__ import annotations

import functools
import math
import random
import tempfile
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import yaml

from stackweight.load.definitions import compile_definitions
from stackweight.load.drivers import LoadInputs
from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.scenario.evaluator import Evaluation
from stackweight.scenario.model import Scenario
from support.history import shop_evaluator

ROUTES = Path(__file__).parents[1] / "fixtures" / "stacks" / "routes"
BLUE, GREEN = "aws_instance.blue", "aws_instance.green"

_SERVERS = """
provider "aws" {{ region = "ap-south-1" }}
resource "aws_instance" "blue" {{
  count         = {blue}
  instance_type = "m6i.large"
}}
resource "aws_instance" "green" {{
  count         = {green}
  instance_type = "m6i.large"
}}
"""
_ALB = """
resource "aws_lb" "main" { load_balancer_type = "application" }
resource "aws_lb_target_group" "tg" {
  for_each = toset(["blue", "green"])
  port     = 80
  protocol = "HTTP"
}
resource "aws_lb_target_group_attachment" "blue" {
  count            = length(aws_instance.blue)
  target_group_arn = aws_lb_target_group.tg["blue"].arn
  target_id        = aws_instance.blue[count.index].id
}
resource "aws_lb_target_group_attachment" "green" {
  count            = length(aws_instance.green)
  target_group_arn = aws_lb_target_group.tg["green"].arn
  target_id        = aws_instance.green[count.index].id
}
resource "aws_lb_listener" "https" {
  load_balancer_arn = aws_lb.main.arn
  port              = 443
  protocol          = "HTTPS"
  default_action {
    type = "forward"
    forward {
      target_group {
        arn    = aws_lb_target_group.tg["blue"].arn
        weight = %d
      }
      target_group {
        arn    = aws_lb_target_group.tg["green"].arn
        weight = %d
      }
    }
  }
}
"""
_RECORDS = """
resource "aws_route53_zone" "z" { name = "example.com" }
resource "aws_route53_health_check" "blue" {
  type = "HTTP"
  port = 80
}
resource "aws_route53_record" "blue" {
  zone_id         = aws_route53_zone.z.zone_id
  name            = "app.example.com"
  type            = "A"
  ttl             = 30
  set_identifier  = "blue"
  records         = [aws_instance.blue[0].private_ip]
  health_check_id = aws_route53_health_check.blue.id
  failover_routing_policy { type = "PRIMARY" }
}
resource "aws_route53_record" "green" {
  zone_id        = aws_route53_zone.z.zone_id
  name           = "app.example.com"
  type           = "A"
  ttl            = 30
  set_identifier = "green"
  records        = [aws_instance.green[0].private_ip]
  failover_routing_policy { type = "SECONDARY" }
}
"""


@functools.cache
def parsed(text: str) -> ParsedStack:
    """Parse one Terraform file."""
    with tempfile.TemporaryDirectory() as directory:
        Path(directory, "main.tf").write_text(text, encoding="utf-8")
        return parse_stack(Path(directory), ParseOptions())


def weighted_text(blue: int = 1, green: int = 1, weights: tuple[int, int] = (90, 10)) -> str:
    """Write two groups of servers behind a load balancer with weights."""
    return _SERVERS.format(blue=blue, green=green) + _ALB % weights


def weighted(blue: int = 1, green: int = 1, weights: tuple[int, int] = (90, 10)) -> ParsedStack:
    """Return two groups of servers behind a load balancer with weights."""
    return parsed(weighted_text(blue, green, weights))


def standby() -> ParsedStack:
    """Return a server that takes over from another when its health check fails."""
    return parsed(_SERVERS.format(blue=1, green=1) + _RECORDS)


def definition(per_s: float, work_ms: float, **more: Any) -> dict[str, Any]:
    """One action of ``per_s`` requests that each need a CPU, of which every server has one."""
    request = {"url": "GET /", "reply": 1000, "steps": [{"do": "compute", "time": f"{work_ms}ms"}]}
    return {
        "version": 1,
        "drivers": {},
        "actions": {"shop": {"rate": str(per_s), "request": request}},
        "runtime": [
            {"target": t, "vcpus": 1, "order": "in_order", "variability": 1.0}
            for t in (BLUE, GREEN)
        ],
        "clients": {"timeout": "1h"},
        **more,
    }


def evaluated(stack: ParsedStack, document: dict[str, Any], **inputs: Any) -> Evaluation:
    """Evaluate a definition document on a stack."""
    scenario = Scenario(name="test", load_inputs=LoadInputs(**inputs))
    definitions = compile_definitions(yaml.safe_dump(document, sort_keys=False))
    return shop_evaluator().evaluate(stack, scenario, definitions, with_sweep=False)


def played(
    per_s: float, groups: Sequence[tuple[float, int, float]], count: int = 400_000
) -> list[float]:
    """Send requests one by one to groups of (share, servers, average work), and return their times.

    A balancer picks the group by its share and then a server at random; each server takes them in
    order, and the work is exponential.
    """
    rng = random.Random(11)
    free = [[0.0] * servers for _, servers, _ in groups]
    shares = [share for share, _, _ in groups]
    now, out = 0.0, []
    for _ in range(count):
        now += rng.expovariate(per_s)
        group = rng.choices(range(len(groups)), shares)[0]
        line = free[group]
        server = rng.randrange(len(line))
        line[server] = max(line[server], now) + rng.expovariate(1 / groups[group][2])
        out.append(line[server] - now)
    return sorted(out[count // 20 :])


def slowest(times: Sequence[float], level: float) -> float:
    """Return a percentile of sorted times."""
    return times[min(math.ceil(level * len(times)), len(times)) - 1]
