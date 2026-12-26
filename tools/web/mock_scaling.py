"""Write the examples that scale for the web app's mock mode, from the engine's own results.

``scaling.json`` is the shop of the core tests in which every kind of thing scales, played
through its day. ``kinds.json`` is one with the less usual kinds: machines under tasks, prepared
functions, Jobs, app plans, units and database nodes. ``fleet.json`` is a platform of 200 parts, of
which 20 groups scale, and takes some minutes. Prices are the official ones the tests keep. Run it
after a change to the engine's results, with the names of the files when not all have to be new:

``python tools/web/mock_scaling.py kinds.json``
"""

from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from typing import Final

ROOT = Path(__file__).resolve().parents[2]
CORE_TESTS = ROOT / "packages" / "core" / "tests"
MOCKS = ROOT / "apps" / "web" / "lib" / "mocks"

sys.path.insert(0, str(CORE_TESTS))
sys.path.insert(0, str(ROOT))

from support.realism import catalog, official_prices  # noqa: E402

from stackweight.access import access_map  # noqa: E402
from stackweight.benchmarks.source import LibraryBenchmarks  # noqa: E402
from stackweight.load.definitions import compile_definitions  # noqa: E402
from stackweight.parsers.base import ParseOptions  # noqa: E402
from stackweight.parsers.registry import parse_stack  # noqa: E402
from stackweight.scenario.evaluator import Evaluator  # noqa: E402
from stackweight.scenario.model import Scenario  # noqa: E402
from stackweight_server.evaluation.explain import PriceStatus, explain  # noqa: E402
from stackweight_server.services.evaluation import drawn_graph, graph_view  # noqa: E402
from tools.web.mock_shop import SNAPSHOT_ID  # noqa: E402

SHOP: Final = CORE_TESTS / "fixtures" / "systems" / "scaling_shop"
KINDS: Final = SHOP.with_name("scaling_kinds")
SERVICES: Final = (
    "accounts", "adverts", "basket", "catalog", "chat", "checkout", "delivery", "feed", "images",
    "invoices", "likes", "login", "media", "offers", "orders", "payments", "photos", "ratings",
    "search", "stock",
)  # fmt: skip

_LONG: Final = 50
"""Figures that make a list a series over the time."""
_EXACT: Final = 1000.0
"""Moments in seconds stay as they are."""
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


def fleet(folder: Path) -> tuple[Path, str]:
    """Write the stack of 200 parts and return it with its load."""
    code, actions = _HEAD, ""
    for n, name in enumerate(SERVICES):
        code += _SERVICE.format(name=name, least=2 + n % 3, most=(6, 9, 14, 40)[n % 4])
        actions += _ACTION.format(name=name, weight=(1, 2, 3, 7, 5)[n % 5])
    (folder / "main.tf").write_text(code, encoding="utf-8")
    load = (
        "# What people do on a platform of 20 services. Test data, not a measured app.\n"
        "version: 1\n\ndrivers:\n  users: {kind: count, value: 200000, unit: users}\n"
        "  calls_per_user: {kind: rate, value: 12, per: users, every: day}\n"
        f"  peak_factor: {{kind: count, value: 3}}\n\nactions:{actions}\n"
        "load_profile: {kind: day, peak: 3, trough: 0.2, peak_hour: 20}\n"
    )
    return folder, load


def build(folder: Path, definitions: str) -> dict[str, object]:
    """Evaluate a stack and return what the server would answer."""
    stack = parse_stack(folder, ParseOptions())
    evaluator = Evaluator(catalog(), official_prices(), LibraryBenchmarks.load_builtin())
    result = evaluator.evaluate(
        stack, Scenario(name="baseline", is_baseline=True), compile_definitions(definitions),
        with_sweep=False,
    )  # fmt: skip
    states = dict(result.estimate.resource_states)
    providers = frozenset(r.provider for r in stack.resources)
    shown = {"estimate", "load", "timeline", "access", "scaling"}
    return {
        "definitions": definitions,
        "graph": graph_view(stack, states, definitions).model_dump(mode="json", by_alias=True),
        "access": access_map(drawn_graph(stack, definitions))[0].model_dump(mode="json"),
        "evaluation": {
            **result.model_dump(mode="json", by_alias=True, include=shown),
            "sweep": None,
            "notes": [],
            "unpriced": [
                n.model_dump(mode="json")
                for n in explain(result.estimate, PriceStatus(active=providers))
            ],
        },
    }


def _short(value: object) -> object:
    """Return the long series of a result with four digits, which is all a chart can show."""
    if isinstance(value, dict):
        return {k: _short(v) for k, v in value.items()}
    if isinstance(value, list):
        if len(value) >= _LONG and all(isinstance(v, float) for v in value):
            return [float(f"{v:.4g}") if v < _EXACT else v for v in value]
        return [_short(v) for v in value]
    return value


def _write(name: str, built: dict[str, object]) -> None:
    text = json.dumps(_short(built), separators=(",", ":"))
    (MOCKS / name).write_text(SNAPSHOT_ID.sub(r"\1-example", text) + "\n", encoding="utf-8")


def main() -> int:
    """Write the files that are asked for, or all three."""
    asked = sys.argv[1:] or ["scaling.json", "kinds.json", "fleet.json"]
    for name, folder in (("scaling.json", SHOP), ("kinds.json", KINDS)):
        if name in asked:
            _write(name, build(folder, (folder / "load.yaml").read_text(encoding="utf-8")))
    if "fleet.json" not in asked:
        return 0
    with tempfile.TemporaryDirectory() as name:
        _write("fleet.json", build(*fleet(Path(name))))
    return 0


if __name__ == "__main__":
    sys.exit(main())
