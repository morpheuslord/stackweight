"""Requests that work, ask another service, and work again, in a container with a CPU limit."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from support.matrix_checks import evaluate, read
from support.small_systems import write

WEB = "kubernetes.kubernetes_deployment.shop/web"
POD = """
apiVersion: apps/v1
kind: Deployment
metadata: {name: web, namespace: shop}
spec:
  replicas: 1
  selector: {matchLabels: {app: web}}
  template:
    metadata: {labels: {app: web}}
    spec:
      containers:
        - name: web
          image: registry.example.com/web:1
          resources: {requests: {cpu: 500m, memory: 512Mi}, limits: {cpu: "1"}}
"""


@pytest.mark.parametrize(
    ("parts", "wait", "mean", "slowest"),
    [
        ((80,), 0, 222, 828),
        ((40, 40), 200, 402, 864),
        ((20, 60), 200, 410, 915),
        ((30, 20, 30), 100, 389, 796),
    ],
)
def test_work_in_parts_is_held_up_as_long_as_was_played(
    tmp_path: Path, parts: tuple[int, ...], wait: int, mean: float, slowest: float
) -> None:
    """One CPU for 100 ms at a time; 8.5 requests a second were played for 11 hours."""
    ask = {"do": "call", "to": "service.partner", "wait": f"{wait}ms"}
    work = [{"do": "compute", "time": f"{ms}ms"} for ms in parts]
    steps = [work[0], *(step for part in work[1:] for step in (ask, part))]
    text = {
        "version": 1,
        "drivers": {"rate": {"kind": "rate", "value": 8.5, "every": "second"}},
        "actions": {"go": {"rate": "drivers.rate", "request": {"at": WEB, "steps": steps}}},
        "services": {"partner": {"kind": "api", "description": "A slow partner"}},
        "runtime": [{"target": WEB, "queue_limit": 200}],
        "load_profile": {"kind": "steady", "duration": "1h", "step": "1m"},
    }
    timeline = evaluate(read(write(tmp_path, {"app.yaml": POD})), yaml.safe_dump(text)).timeline
    assert timeline is not None
    action = timeline.actions[0]
    assert action.mean_ms[-1] == pytest.approx(mean, rel=0.1)
    # Parts that follow soon meet the same crowd, but the model takes a new one for each.
    assert action.p95_ms[-1] == pytest.approx(slowest, rel=0.15 if wait > 100 else 0.18)


DATABASE = """
provider "aws" { region = "ap-south-1" }
resource "aws_instance" "db" {
  ami           = "ami-1"
  instance_type = "m6i.large"
}
"""


@pytest.mark.parametrize("places", [None, 40])
def test_the_wait_behind_a_container_is_not_cut_to_its_own(
    tmp_path: Path, places: int | None
) -> None:
    """2.4 requests a second need half a second of two CPUs each, after 10 ms in a container."""
    web: dict[str, object] = {"target": WEB}
    if places is not None:
        web["concurrency"] = places
    steps = [{"do": "compute", "time": "10ms"},
             {"do": "compute", "time": "500ms", "to": "aws_instance.db"}]  # fmt: skip
    text = {
        "version": 1,
        "drivers": {"rate": {"kind": "rate", "value": 2.4, "every": "second"}},
        "actions": {"go": {"rate": "drivers.rate", "request": {"at": WEB, "steps": steps}}},
        "runtime": [web],
        "load_profile": {"kind": "steady", "duration": "1h", "step": "1m"},
    }
    stack = read(write(tmp_path, {"app.yaml": POD, "main.tf": DATABASE}))
    timeline = evaluate(stack, yaml.safe_dump(text)).timeline
    assert timeline is not None
    # Two servers at 60%: a time of 500 / (1 - 0.6 ** 2) for exponential work.
    assert timeline.actions[0].mean_ms[-1] == pytest.approx(10 + 781, rel=0.06)
