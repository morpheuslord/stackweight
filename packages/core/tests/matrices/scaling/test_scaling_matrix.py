"""Matrix 6: dynamic scaling and load distribution, from every format.

Each combination is a stack as people write it, with the value files of its environments, and the
same system played request by request by simulators that share nothing with the model: every
autoscaler is written from its platform's documentation or source (:mod:`support.autoscalers`),
every balancer from its own (:mod:`support.fleet`). Compared are the instances over time, failed
requests, response times up to 90% load, what fails first and the cost of the time.

A few run with every build. All of them:

    STACKWEIGHT_MATRIX=1 uv run pytest packages/core/tests/matrices/scaling
"""

from __future__ import annotations

from typing import Final

import pytest
from support import scenes_balancing, scenes_machines, scenes_pods
from support.full_matrix import WEEKLY
from support.scaling_scenes import Scene, check

SCENES: Final = [*scenes_machines.scenes(), *scenes_pods.scenes(), *scenes_balancing.scenes()]
ALWAYS: Final = (
    "ASG, minimum too low for a spike",
    "ECS on Fargate, CPU target",
    "HPA, CPU, YAML",
    "HPA, requests a second per pod",
    "Service, any pod at random",
)
"""One of each kind of scaler, and one without."""


def _cases() -> list[object]:
    return [pytest.param(s, id=s.name, marks=() if s.name in ALWAYS else WEEKLY) for s in SCENES]


@pytest.mark.no_cover
@pytest.mark.parametrize("scene", _cases())
def test_scaling(scene: Scene) -> None:
    missed = [str(c) for c in check(scene) if not c.ok]
    assert not missed, f"{scene.expected}\n" + "\n".join(missed)


def test_every_combination_is_there() -> None:
    names = [s.name for s in SCENES]
    assert len(set(names)) == len(names)
    assert 56 <= len(names) <= 60
    assert set(ALWAYS) <= set(names)
