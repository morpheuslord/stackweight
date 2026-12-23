from __future__ import annotations

import pytest

from stackweight.progress import (
    EtaEstimator,
    Progress,
    StageReporter,
    Throttle,
    describe,
    format_eta,
)


class Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


def test_describe_counts_the_running_step() -> None:
    assert describe(Progress("sweep", 6, 20, 0.3)) == "Load sweep: point 7 of 20"
    assert describe(Progress("sweep", 20, 20, 1.0)) == "Load sweep: point 20 of 20"
    assert (
        describe(Progress("saturation", 0, 12, 0.1)) == "Finding saturation points: check 1 of 12"
    )


def test_describe_pricing_counts_resources_done() -> None:
    assert describe(Progress("pricing", 312, 500, 0.5)) == "Pricing: 312 of 500 resources"


def test_describe_one_step_stages_have_no_counts() -> None:
    assert describe(Progress("load", 0, 1, 0.1)) == "Routing the load"
    assert describe(Progress("scenario", 1, 1, 0.1)) == "Applying the scenario"
    assert describe(Progress("sweep", 0, 1, 0.1)) == "Load sweep"


@pytest.mark.parametrize(
    ("seconds", "text"),
    [
        (None, None),
        (0.0, None),
        (1.9, None),
        (float("inf"), None),
        (float("nan"), None),
        (2.0, "about 2 s left"),
        (7.4, "about 7 s left"),
        (12.0, "about 10 s left"),
        (13.0, "about 15 s left"),
        (59.0, "about 60 s left"),
        (75.0, "about 1 min left"),
        (190.0, "about 3 min left"),
    ],
)
def test_format_eta(seconds: float | None, text: str | None) -> None:
    assert format_eta(seconds) == text


def test_stage_reporter_weights_stages() -> None:
    seen: list[Progress] = []
    step = StageReporter(seen.append, {"load": 1.0, "sweep": 3.0}).step
    step("load", 0, 1)
    step("load", 1, 1)
    step("sweep", 0, 3)
    step("sweep", 1, 3)
    step("sweep", 3, 3)
    assert [p.fraction for p in seen] == [0.0, 0.25, 0.25, 0.5, 1.0]
    assert seen[3] == Progress("sweep", 1, 3, 0.5)


def test_stage_reporter_finishes_empty_stages_and_ignores_repeats() -> None:
    seen: list[Progress] = []
    step = StageReporter(seen.append, {"saturation": 1.0, "pricing": 1.0}).step
    step("saturation", 0, 0)
    step("saturation", 0, 0)
    step("pricing", 9, 4)
    assert [(p.stage, p.done, p.total, p.fraction) for p in seen] == [
        ("saturation", 0, 0, 0.5),
        ("pricing", 4, 4, 1.0),
    ]


def test_stage_reporter_unknown_stage_counts_for_nothing() -> None:
    seen: list[Progress] = []
    step = StageReporter(seen.append, {"load": 1.0}).step
    step("sweep", 1, 2)
    assert seen[0].fraction == 0.0


def test_throttle_passes_first_stage_changes_and_stage_ends() -> None:
    clock = Clock()
    passed: list[Progress] = []
    throttle = Throttle(passed.append, interval=0.5, clock=clock)
    throttle(Progress("sweep", 0, 20, 0.0))
    clock.now += 0.1
    throttle(Progress("sweep", 1, 20, 0.05))  # too soon
    clock.now += 0.5
    throttle(Progress("sweep", 2, 20, 0.1))  # due
    clock.now += 0.1
    throttle(Progress("sweep", 20, 20, 1.0))  # last step of the stage
    throttle(Progress("pricing", 0, 5, 1.0))  # new stage
    assert [p.done for p in passed] == [0, 2, 20, 0]


def test_eta_waits_for_data_then_estimates() -> None:
    clock = Clock()
    eta = EtaEstimator(clock=clock)
    clock.now += 0.2
    assert eta.update(0.1) is None  # too early
    clock.now += 0.8
    assert eta.update(0.01) is None  # too little done
    assert eta.update(0.25) == pytest.approx(3.0)  # 0.25 per s, 0.75 left
    assert eta.elapsed == pytest.approx(1.0)
    assert eta.update(1.0) == 0.0


def test_eta_smooths_a_sudden_change() -> None:
    clock = Clock()
    eta = EtaEstimator(clock=clock, smoothing=0.5)
    clock.now += 1.0
    first = eta.update(0.1)  # rate 0.1 per s
    clock.now += 0.1
    second = eta.update(0.5)  # raw rate 0.4545, smoothed 0.2773
    assert first == pytest.approx(9.0)
    assert second is not None
    assert second == pytest.approx(0.5 / (0.1 + 0.5 * (0.5 / 1.1 - 0.1)))
    assert second > 0.5 / (0.5 / 1.1)  # slower to fall than the raw estimate
