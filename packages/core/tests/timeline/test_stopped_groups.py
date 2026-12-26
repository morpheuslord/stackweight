"""Groups that take so many requests at once, and stop while they have some of them."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from support.matrix_checks import evaluate, read
from support.small_systems import write

from stackweight.timeline.result import Timeline

WEB = "kubernetes.kubernetes_deployment.shop/web"
ASG = "aws_autoscaling_group.web"
WORKER = "kubernetes.kubernetes_deployment.shop/worker"
STOPS = {"at": 1200, "lasts": 600, "capacity": 0}
POINTS = [[0, 0.5], [600, 0.5], [610, 2], [1200, 2], [1210, 0.3], [3600, 0.3]]
GROUP = """
provider "aws" { region = "ap-south-1" }
resource "aws_launch_template" "web" {
  name          = "web"
  image_id      = "ami-0abc"
  instance_type = "m6i.large"
}
resource "aws_autoscaling_group" "web" {
  min_size           = 2
  desired_capacity   = 2
  max_size           = 2
  availability_zones = ["ap-south-1a", "ap-south-1b"]
  launch_template { id = aws_launch_template.web.id }
}
"""


def _pods(name: str, replicas: int, cpu: str) -> str:
    return f"""
apiVersion: apps/v1
kind: Deployment
metadata: {{name: {name}, namespace: shop}}
spec:
  replicas: {replicas}
  selector: {{matchLabels: {{app: {name}}}}}
  template:
    metadata: {{labels: {{app: {name}}}}}
    spec:
      containers:
        - name: {name}
          image: registry.example.com/{name}:1
          resources: {{requests: {{cpu: {cpu}, memory: 512Mi}}, limits: {{cpu: "1"}}}}
"""


def _play(folder: Path, files: dict[str, str], text: str) -> Timeline:
    timeline = evaluate(read(write(folder, files)), text).timeline
    assert timeline is not None
    return timeline


def _definition(at: str, rate: float, request: dict[str, Any], **action: Any) -> str:
    return yaml.safe_dump({
        "version": 1,
        "drivers": {"rate": {"kind": "rate", "value": rate, "every": "second"}},
        "actions": {"go": {"rate": "drivers.rate", "request": request, **action}},
        "runtime": [{"target": at, "concurrency": 2}],
        "load_profile": {"kind": "points", "step": 10, "points": POINTS,
                         "events": [{"target": at, **STOPS}]},
    })  # fmt: skip


def test_a_queue_keeps_its_messages_while_its_workers_are_stopped(tmp_path: Path) -> None:
    """Three workers do six messages of half a second a second; eight come, and two of them stay."""
    files = {
        "main.tf": 'resource "aws_sqs_queue" "jobs" { name = "jobs" }\n',
        "app.yaml": _pods("worker", 3, "1"),
    }
    steps = [{"do": "queue_message", "to": "aws_sqs_queue.jobs", "times": 0, "wait": "0ms"},
             {"do": "compute", "time": "500ms"}]  # fmt: skip
    text = _definition(WORKER, 4, {"steps": steps}, runs_on=WORKER)
    timeline = _play(tmp_path, files, text)
    action = timeline.actions[0]
    pool = next(p for p in timeline.pools if "worker" in p.address)
    waiting = pool.waiting or []
    size = timeline.times_s[1] - timeline.times_s[0]
    first, last = (int(t / size) for t in (1200, 1799))
    assert waiting[first] > 1000
    assert sum(action.served_per_s[first : last + 1]) == 0
    assert waiting[last] - waiting[first] == pytest.approx(599 * 1.2, rel=0.05)
    came, done = (size * sum(x[1:]) for x in (action.attempts_per_s, action.served_per_s))
    assert came - done == pytest.approx(waiting[-1] - waiting[0], abs=0.02 * came)


@pytest.mark.parametrize("at", [WEB, ASG])
def test_requests_fail_while_an_overloaded_group_is_stopped(tmp_path: Path, at: str) -> None:
    pods = at == WEB
    files = {"app.yaml": _pods("web", 2, "500m")} if pods else {"main.tf": GROUP}
    request = {"at": at, "steps": [{"do": "compute", "time": "250ms"}]}
    timeline = _play(tmp_path, files, _definition(at, 16, request))
    size = timeline.times_s[1] - timeline.times_s[0]
    errors = timeline.actions[0].error_rate
    assert set(errors[int(1210 / size) : int(1790 / size)]) == {1.0}
    assert errors[-1] == 0


@pytest.mark.parametrize("step", [15, 17.6875])
def test_nothing_fails_when_the_requests_end(tmp_path: Path, step: float) -> None:
    """Two instances at a quarter of their CPU, and then nobody comes any more."""
    request = {"at": ASG, "steps": [{"do": "compute", "time": "290ms"}]}
    text = yaml.safe_load(_definition(ASG, 3.72, request))
    points = [[0, 1], [1200, 1], [1260, 0], [2700, 0], [2820, 2], [3600, 2]]
    text["load_profile"] = {"kind": "points", "points": points, "step": step}
    text["runtime"] = [{"target": ASG, "queue_limit": 20}]
    timeline = _play(tmp_path, {"main.tf": GROUP}, yaml.safe_dump(text))
    assert max(timeline.actions[0].error_rate) < 0.001
    assert [f for f in timeline.findings if f.kind == "errors"] == []
