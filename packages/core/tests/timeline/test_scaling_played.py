"""Groups that random settings found: each is played by a simulator and by the model."""

from __future__ import annotations

from support import scaling_code as code
from support.autoscalers import PodMetric
from support.scaling_scenes import Scene, check
from support.scenes_machines import definition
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
