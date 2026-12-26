"""``.inf``, ``.nan`` and ``1e999`` are no count or size: they are named and end nothing."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from stackweight.characters import load_json
from stackweight.parsers.azure.arm.reader import read_json
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.kubernetes.documents import plain_scalar
from stackweight.parsers.registry import parse_stack
from stackweight.scenario.apply import _count
from stackweight.scenario.model import ScenarioError
from stackweight.yamlsafe import load_yaml

DEPLOYMENT = """apiVersion: apps/v1
kind: Deployment
metadata: {{name: web}}
spec:
  replicas: {0}
  template:
    spec:
      containers:
        - {{name: app, image: nginx, resources: {{requests: {{cpu: 100m, memory: 64Mi}}}}}}
"""


@pytest.mark.parametrize("written", [".inf", "-.inf", ".nan", "1e999"])
def test_a_number_of_pods_without_end_is_unknown(tmp_path: Path, written: str) -> None:
    (tmp_path / "web.yaml").write_text(DEPLOYMENT.format(written))
    stack = parse_stack(tmp_path, ParseOptions())
    json.loads(stack.to_canonical_json(), parse_constant=pytest.fail)
    (web,) = [r for r in stack.resources if r.type == "kubernetes_deployment"]
    assert web.attributes["replicas"].reason == f"'{written}' is not a number of pods"


def test_every_reader_keeps_the_text() -> None:
    assert load_yaml("[.inf, -.INF, .nan, 1.0e+999, 1.5]") == [
        ".inf", "-.INF", ".nan", "1.0e+999", 1.5,
    ]  # fmt: skip
    assert load_json("[1e999, NaN, -Infinity, 1.5]") == ["1e999", "NaN", "-Infinity", 1.5]
    assert read_json("[1e999, 1.5]") == ["1e999", 1.5]
    assert plain_scalar(".inf") == ".inf"


@pytest.mark.parametrize("value", [float("inf"), float("nan"), 2.5])
def test_a_scenario_refuses_such_a_count(value: float) -> None:
    with pytest.raises(ScenarioError, match="must be a whole number"):
        _count(value, "aws_instance.web")


def test_a_module_block_with_an_endless_count_in_json(tmp_path: Path) -> None:
    block = {"resource": {"aws_sqs_queue": {"q": {"name": "q", "count": "?"}}}}
    (tmp_path / "main.tf.json").write_text(json.dumps(block).replace('"?"', "1e999"))
    stack = parse_stack(tmp_path, ParseOptions())
    assert [r.address for r in stack.resources] == ["aws_sqs_queue.q[*]"]
    assert [u.attribute for u in stack.unknowns] == ["count"]
