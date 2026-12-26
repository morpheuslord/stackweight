"""Groups that take so many requests at once, and stop while they have some of them."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from support import scaling_code as code
from support.played import play, pool_of
from support.scenes_machines import ASG
from support.scenes_pods import WEB

WORKER = "kubernetes.kubernetes_deployment.shop/worker"
STOPS = {"at": 1200, "lasts": 600, "capacity": 0}
POINTS = [[0, 0.5], [600, 0.5], [610, 2], [1200, 2], [1210, 0.3], [3600, 0.3]]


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
        "app.yaml": code.deployment("worker", 3, cpu='"1"'),
    }
    steps = [{"do": "queue_message", "to": "aws_sqs_queue.jobs", "times": 0, "wait": "0ms"},
             {"do": "compute", "time": "500ms"}]  # fmt: skip
    text = _definition(WORKER, 4, {"steps": steps}, runs_on=WORKER)
    timeline = play(tmp_path, files, text)
    action, pool = timeline.actions[0], pool_of(timeline, "worker")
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
    files = {"app.yaml": code.deployment()} if pods else {"main.tf": code.group()}
    request = {"at": at, "steps": [{"do": "compute", "time": "250ms"}]}
    timeline = play(tmp_path, files, _definition(at, 16, request))
    size = timeline.times_s[1] - timeline.times_s[0]
    errors = timeline.actions[0].error_rate
    assert set(errors[int(1210 / size) : int(1790 / size)]) == {1.0}
    assert errors[-1] == 0
