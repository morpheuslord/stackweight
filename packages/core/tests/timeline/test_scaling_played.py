"""Groups that random settings found: each is played by a simulator and by the model."""

from __future__ import annotations

from functools import partial

from support import scaling_code as code
from support.autoscalers import AwsGroup, PodMetric, Tracking
from support.fleet import Fleet
from support.scaling_scenes import Part, Scene, check
from support.scenes_machines import ASG, M6I, definition, fleet
from support.scenes_pods import WEB, workload


def test_pods_that_scale_by_the_memory_of_a_few_large_requests() -> None:
    """Some 21 requests of 55 MiB hold 1.2 GiB on average, and often half as much again."""
    memory = PodMetric("memory", 60, 512)
    partner = {"kind": "api", "description": "A slow partner"}
    given = {"work": 0.08, "ready_after": 40.0, "wait": 1.1, "memory": 55.0}
    text = definition(
        WEB, 18.0, work=0.08, ready=40,
        steps=({"do": "call", "to": "service.partner", "wait": "1100ms"},),
        request={"memory": "55MiB"}, services={"partner": partner},
    )  # fmt: skip
    files = {
        "k8s/0.yaml": code.deployment(),
        "k8s/1.yaml": code.service(),
        "k8s/2.yaml": code.hpa(code.cpu_metric(60, "memory"), least=2, most=12),
    }
    flat = ((0.0, 1.0), (2400.0, 1.0))
    part = workload(memory, given=given)
    scene = Scene("memory", "", files, text, 18.0, flat, (part,), before=900.0)
    assert [str(c) for c in check(scene) if not c.ok] == []


def test_machines_that_scale_by_the_bytes_of_few_requests() -> None:
    """Three get 58 or 59 requests of 1 MB a minute, and now and then the 60 that add a fourth."""
    body, rate = 1_000_000, 2.925
    tf = code.group(code.tracking("ASGAverageNetworkIn", 60 * body, "net"), least=3, most=8)
    text = definition(ASG, rate, work=0.2, ready=60, request={"body": body})
    rules = (Tracking("network", 60 * body),)

    def scaler(group: Fleet, slow: bool) -> AwsGroup:
        return AwsGroup(group, 3, 8, rules, one_by_one=slow, warm_up=300.0, bytes_each=body)

    part = Part(ASG, partial(fleet, count=3, work=0.2, ready_after=60.0), scaler, M6I)
    files = {"infra/main.tf": tf}
    flat = ((0.0, 1.0), (7200.0, 1.0))
    scene = Scene("network", "", files, text, rate, flat, (part,), open_rule=True, before=1800.0)
    assert [str(c) for c in check(scene) if not c.ok] == []
