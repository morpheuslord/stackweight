"""Limits on what requests hold while they run: memory, connections and ports."""

from __future__ import annotations

import pytest
import yaml
from support.estimating import resource
from support.modelled import model_from

from stackweight.timeline.findings import find_problems
from stackweight.timeline.model import LoadModel
from stackweight.timeline.profiles import Curve
from stackweight.timeline.simulate import simulate

POD = "kubernetes_deployment.web"


def pod(rate: float, memory: str = "2MiB") -> LoadModel:
    """Return a pod that does 200 requests a second and has memory for 256 of 2 MiB at once."""
    steps = [{"do": "compute", "time": "10ms"}]
    model, _ = model_from(
        yaml.safe_dump({
            "version": 1,
            "drivers": {"rate": {"kind": "rate", "value": rate, "every": "second"}},
            "actions": {"go": {"rate": "drivers.rate",
                               "request": {"at": POD, "memory": memory, "steps": steps}}},
            "clients": {"timeout": "60s"},
        }),
        [resource(POD, attrs={"replicas": 1, "pod_cpu_limit": 2, "pod_cpu_request": 2,
                              "pod_memory_limit_gib": 0.5})],
    )  # fmt: skip
    return model


@pytest.mark.parametrize("step", [5.0, 20.0, 60.0, 300.0])
@pytest.mark.parametrize("over", [1.1, 1.5, 3.0])
def test_a_full_limit_lets_in_as_many_as_end(over: float, step: float) -> None:
    """With the memory full of waiting requests, the pod answers 200 a second and refuses the rest.

    It used to refuse nearly all in one step, and let all of them in during the next.
    """
    run = simulate(pod(200 * over), Curve(step, [1.0] * 40, repeats=False))
    errors = run.series.errors[0]
    assert errors == pytest.approx([1 - 1 / over] * 40, abs=0.02)
    # 256 requests at 200 a second.
    assert run.series.mean[0][-1] == pytest.approx(256 / 200 * 1000, rel=0.1)


def test_the_cpu_that_fills_the_memory_is_named_with_all_it_is_asked_for() -> None:
    model = pod(300)
    found = find_problems(model, simulate(model, Curve(60, [1.0] * 40, repeats=False)))
    broken = [f for f in found if f.severity == "breaks"]
    cpu = next(f for f in broken if "CPU" in f.message)
    assert cpu.worst == pytest.approx(1.5, abs=0.02)
    memory = next(f for f in broken if "memory" in f.message)
    assert memory.caused_by is not None
    assert found[memory.caused_by] is cpu


def test_short_requests_hold_their_rate_times_their_time() -> None:
    """At half of its CPU no queue is behind the limit, and what is held is rate times time."""
    model = pod(100, memory="100MiB")
    run = simulate(model, Curve(60, [1.0] * 10, repeats=False))
    station = next(s for s, x in enumerate(model.stations) if x.dimension == "memory_mb")
    held = 100 * run.series.mean[0][-1] / 1000 * 100
    assert run.series.use[station][-1] * 512 == pytest.approx(held, rel=0.1)
