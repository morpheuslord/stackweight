"""Progress reports for long computations: the stage, counts done, the fraction and time left.

An engine that takes a progress callback calls it after each unit of work with the stage it is
in and how many of that stage's steps are done. The evaluator turns those steps into a
:class:`Progress`, which also carries the fraction of the whole evaluation done. Callbacks
must be cheap: :class:`Throttle` drops reports that come faster than a display needs, and
:class:`EtaEstimator` turns elapsed time and the fraction done into a smoothed estimate of the
time left. Nothing here changes what an engine computes.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Final, Literal

__all__ = [
    "STAGE_LABELS",
    "EtaEstimator",
    "Progress",
    "ProgressCallback",
    "ProgressStage",
    "StageReporter",
    "StepCallback",
    "Throttle",
    "describe",
    "format_eta",
]

type ProgressStage = Literal["scenario", "load", "saturation", "pricing", "sweep"]
type StepCallback = Callable[[ProgressStage, int, int], None]
"""Called by an engine with ``(stage, done, total)`` after a step."""

STAGE_LABELS: Final[Mapping[ProgressStage, str]] = {
    "scenario": "Applying the scenario",
    "load": "Routing the load",
    "saturation": "Finding saturation points",
    "pricing": "Pricing",
    "sweep": "Load sweep",
}
_UNITS: Final[Mapping[ProgressStage, str]] = {
    "saturation": "check",
    "pricing": "resource",
    "sweep": "point",
}
MIN_SHOWN_SECONDS: Final = 2.0
"""A time left below this is not worth showing."""


@dataclass(frozen=True, slots=True)
class Progress:
    """One progress report.

    Attributes:
        stage: The stage running.
        done: Steps of the stage done.
        total: Steps in the stage; ``done == total`` when the stage is finished.
        fraction: Fraction of the whole computation done, from 0 to 1.
    """

    stage: ProgressStage
    done: int
    total: int
    fraction: float


type ProgressCallback = Callable[[Progress], None]


def describe(progress: Progress) -> str:
    """Return plain words for a report, such as ``Load sweep: point 7 of 20``.

    Stages with one step have no counts: ``Routing the load``.
    """
    label = STAGE_LABELS[progress.stage]
    unit = _UNITS.get(progress.stage)
    if unit is None or progress.total <= 1:
        return label
    if progress.stage == "pricing":
        return f"{label}: {progress.done} of {progress.total} resources"
    return f"{label}: {unit} {min(progress.done + 1, progress.total)} of {progress.total}"


def format_eta(seconds: float | None) -> str | None:
    """Return ``about 12 s left`` or ``about 3 min left``; None when unknown or under 2 s."""
    if seconds is None or not math.isfinite(seconds) or seconds < MIN_SHOWN_SECONDS:
        return None
    if seconds < 10:
        return f"about {round(seconds)} s left"
    if seconds < 60:
        return f"about {max(10, 5 * round(seconds / 5))} s left"
    return f"about {round(seconds / 60)} min left"


class StageReporter:
    """Turns ``(stage, done, total)`` steps into :class:`Progress` with an overall fraction.

    Each stage has a weight: roughly its share of the run time. The fraction is the weight of
    finished stages plus the done share of the running one, over the total weight.

    Args:
        callback: Where reports go.
        weights: Weight of each stage that will run, in order.
    """

    def __init__(self, callback: ProgressCallback, weights: Mapping[ProgressStage, float]) -> None:
        """Keep the callback and the weights."""
        self._callback = callback
        self._weights = dict(weights)
        self._total = sum(self._weights.values()) or 1.0
        self._finished = 0.0
        self._closed: set[ProgressStage] = set()

    def step(self, stage: ProgressStage, done: int, total: int) -> None:
        """Report ``done`` of ``total`` steps of ``stage``; a stage with no steps is finished."""
        weight = self._weights.get(stage, 0.0)
        if stage in self._closed:
            return
        share = 1.0 if total <= 0 else min(done, total) / total
        fraction = min(1.0, (self._finished + weight * share) / self._total)
        if share >= 1.0:
            self._finished += weight
            self._closed.add(stage)
        self._callback(Progress(stage=stage, done=min(done, total), total=total, fraction=fraction))


class Throttle:
    """Passes a report on at most once per ``interval`` seconds.

    The first report, the first of each new stage and the last step of a stage always pass,
    so a display never stays on a stale stage.

    Args:
        callback: Where reports that pass go.
        interval: Shortest time between two passed reports, in seconds.
        clock: A monotonic clock, for tests.
    """

    def __init__(
        self,
        callback: ProgressCallback,
        interval: float = 0.2,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """Keep the callback, the interval and the clock."""
        self._callback = callback
        self._interval = interval
        self._clock = clock
        self._last_at: float | None = None
        self._last_stage: ProgressStage | None = None

    def __call__(self, progress: Progress) -> None:
        """Pass ``progress`` on when it is due."""
        now = self._clock()
        due = (
            self._last_at is None
            or progress.stage != self._last_stage
            or progress.done >= progress.total
            or now - self._last_at >= self._interval
        )
        if not due:
            return
        self._last_at = now
        self._last_stage = progress.stage
        self._callback(progress)


class EtaEstimator:
    """Estimates the time left from elapsed time and the fraction done.

    The rate (fraction per second since the start) is smoothed with an exponential moving
    average, so one slow or fast step does not make the estimate jump. No estimate is given
    before ``min_fraction`` is done or ``min_elapsed`` seconds have passed.

    Args:
        clock: A monotonic clock, for tests.
        smoothing: Weight of the newest rate, from 0 (never changes) to 1 (no smoothing).
        min_fraction: Fraction done before the first estimate.
        min_elapsed: Seconds before the first estimate.
    """

    def __init__(
        self,
        *,
        clock: Callable[[], float] = time.monotonic,
        smoothing: float = 0.3,
        min_fraction: float = 0.02,
        min_elapsed: float = 0.5,
    ) -> None:
        """Start the clock."""
        self._clock = clock
        self._start = clock()
        self._smoothing = smoothing
        self._min_fraction = min_fraction
        self._min_elapsed = min_elapsed
        self._rate: float | None = None

    @property
    def elapsed(self) -> float:
        """Seconds since the estimator was made."""
        return self._clock() - self._start

    def update(self, fraction: float) -> float | None:
        """Return the seconds left at ``fraction`` done; None while there is too little data."""
        elapsed = self.elapsed
        if fraction >= 1.0:
            return 0.0
        if fraction < self._min_fraction or elapsed < self._min_elapsed or elapsed <= 0:
            return None
        rate = fraction / elapsed
        self._rate = (
            rate if self._rate is None else self._rate + self._smoothing * (rate - self._rate)
        )
        if self._rate <= 0:
            return None
        return (1.0 - fraction) / self._rate
