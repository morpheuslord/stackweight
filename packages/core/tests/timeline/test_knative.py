"""Knative's autoscaler against a second writing of its source, tick by tick.

:class:`Kpa` follows ``Scale`` in pkg/autoscaler/scaling/autoscaler.go of knative/serving, read on
26 December 2026. Both get the same requests at once, whatever pods there are, so what is compared
is the autoscaler alone.
"""

from __future__ import annotations

import math
from collections import deque
from collections.abc import Callable
from pathlib import Path

import pytest
from support.played import play
from support.scaling_cases import links_of, read_scaling

from stackweight.timeline.rules import scaling_of
from stackweight.timeline.scaler import Scaler
from stackweight.timeline.scaling import Scaling

KIND = "kubernetes_knative_service"
START_S = 4.0


def service(notes: str = "", concurrency: int | None = None, more: str = "") -> str:
    limit = f"      containerConcurrency: {concurrency}\n" if concurrency is not None else ""
    return f"""
apiVersion: serving.knative.dev/v1
kind: Service
metadata: {{name: web, namespace: shop}}
spec:
  template:
    metadata: {{annotations: {{{notes}}}}}
    spec:
{limit}      containers:
        - name: web
          image: shop/web:1
          resources: {{requests: {{cpu: 500m, memory: 256Mi}}, limits: {{cpu: "1"}}}}
{more}"""


def note(**given: str) -> str:
    return ", ".join(
        f"autoscaling.knative.dev/{k.replace('_', '-')}: '{v}'" for k, v in given.items()
    )


def read(folder: Path, text: str) -> Scaling:
    return read_scaling(folder, {"yaml": text}, KIND)


class Kpa:
    """The controller, with the names of its source."""

    def __init__(self, ready: int, target: float, most: int, window: int = 60) -> None:
        """Start with pods that have had nothing special to do."""
        self.ready = ready
        self.target = target
        self.most = most
        self.window = window
        self.seen: deque[float] = deque(maxlen=window)
        self.panic_time: float | None = None
        self.max_panic_pods = 0
        self.starting: list[tuple[float, int]] = []
        self.wanted = ready

    def second(self, now: float, total: float) -> None:
        """Take the metric of one second, and decide at every other one."""
        self.seen.append(total)
        self.ready += sum(n for due, n in self.starting if due <= now)
        self.starting = [(due, n) for due, n in self.starting if due > now]
        if now % 2 == 0:
            self.scale(now)

    def scale(self, now: float) -> None:
        """Decide."""
        ready = max(1, self.ready)
        stable = sum(self.seen) / len(self.seen)
        last = list(self.seen)[-max(round(self.window * 0.1), 1) :]
        most_up, most_down = math.ceil(1000 * ready), math.floor(ready / 2)
        dspc = math.ceil(stable / self.target - 1e-9)
        dppc = math.ceil(sum(last) / len(last) / self.target - 1e-9)
        wish = min(max(dspc, most_down), most_up)
        burst = min(max(dppc, most_down), most_up)
        over = dppc / ready >= 2
        if over:
            self.panic_time = now
        elif self.panic_time is not None and self.panic_time + self.window < now:
            self.panic_time, self.max_panic_pods = None, 0
        if self.panic_time is not None:
            self.max_panic_pods = max(self.max_panic_pods, wish, burst)
            wish = self.max_panic_pods
        wish = min(max(wish, 1), self.most)
        if wish > self.wanted:
            self.starting.append((now + START_S, wish - self.wanted))
        elif wish < self.wanted:
            self.ready -= self.wanted - wish  # none is starting any more in these loads
        self.wanted = wish


def level(points: list[tuple[float, float]]) -> Callable[[float], float]:
    def at(t: float) -> float:
        return next(v for start, v in reversed(points) if t >= start)

    return at


@pytest.mark.follows("kubernetes_knative_service: pods, by requests")
@pytest.mark.parametrize(
    ("points", "name"),
    [
        ([(0, 100), (100, 150), (400, 100)], "without a burst"),
        ([(0, 100), (100, 900), (400, 100)], "a burst"),
        ([(0, 100), (100, 900), (112, 100)], "a short burst"),
        ([(0, 100), (100, 400), (130, 1300), (300, 700), (360, 60)], "one burst after another"),
        ([(0, 900), (100, 60)], "a fall"),
    ],
)
def test_the_scaler_does_what_the_controller_does(
    points: list[tuple[float, float]], name: str, tmp_path: Path
) -> None:
    rule = read(tmp_path, service(note(min_scale="1", max_scale="40"), concurrency=50))
    assert rule.target == 35, name
    load = level(points)
    first = math.ceil(load(0) / 35)
    real = Kpa(first, 35, 40)
    model = Scaler(rule, START_S, float(first))
    counts: list[tuple[int, float]] = []
    for t in range(1, 700):
        total = load(t - 1)
        real.second(float(t), total)
        model.arrive(float(t - 1), 1.0)
        each = total / max(model.ready, 1.0)
        model.observe(float(t), 1.0, [each] * len(model.rules))
        counts.append((real.wanted, model.wanted))
    # A pod joins at the end of a second in one and at its start in the other: one tick apart.
    for t, (_, played) in enumerate(counts):
        near = [wanted for wanted, _ in counts[max(t - 2, 0) : t + 3]]
        assert min(near) <= played <= max(near), (t, played, near)


def test_the_figures_of_the_code(tmp_path: Path) -> None:
    usual = read(tmp_path / "a", service())
    assert (usual.metric, usual.target) == ("concurrency", 70)
    assert [r.window for r in usual.rules] == [60, 6]
    assert [r.panic for r in usual.rules] == [0, 2]
    assert usual.idle is not None
    # One pod has room for less than the burst of 211, so the activator is in the way already.
    assert (usual.idle.after, usual.idle.holds, usual.min) == (60, True, 1)

    notes = {"metric": "rps", "target": "150", "window": "40s", "min_scale": "0"}
    notes |= {"target_utilization_percentage": "80", "target_burst_capacity": "0"}
    rate = read(tmp_path / "b", service(note(**notes)))
    assert (rate.metric, rate.target, rate.window) == ("requests", 120, 40)
    assert rate.idle is not None
    assert rate.idle.after == 40 + 30, "the grace period, as no activator is in the way"

    older = "autoscaling.knative.dev/target: '80', autoscaling.knative.dev/minScale: '3'"
    limited = read(tmp_path / "c", service(older, 20))
    assert (limited.target, limited.min, limited.idle) == (14, 3, None)


def test_the_settings_of_the_cluster(tmp_path: Path) -> None:
    text = (
        service()
        + """---
apiVersion: v1
kind: ConfigMap
metadata: {name: config-autoscaler, namespace: knative-serving}
data:
  container-concurrency-target-percentage: "0.5"
  scale-to-zero-pod-retention-period: 5m
  scale-down-delay: 90s
  max-scale: "12"
"""
    )
    found = read(tmp_path, text)
    assert (found.target, found.max, found.window_in) == (50, 12, 90)
    assert found.idle is not None
    assert found.idle.after == 360


def test_the_class_of_the_pod_autoscaler(tmp_path: Path) -> None:
    notes = {"class": "hpa.autoscaling.knative.dev", "metric": "cpu", "target": "65"}
    found = read(tmp_path, service(note(**notes, min_scale="2", max_scale="9")))
    assert (found.name, found.metric, found.target) == ("HorizontalPodAutoscaler", "cpu", 65)
    assert (found.min, found.max, found.idle) == (2, 9, None)


def test_an_older_revision_is_named(tmp_path: Path) -> None:
    more = "  traffic: [{latestRevision: true, percent: 90}, {revisionName: web-1, percent: 10}]\n"
    links = links_of(tmp_path, {"yaml": service(more=more)})
    found = scaling_of(links.typed(KIND)[0], links)
    assert found is not None
    assert "10% of its requests" in found.unread[0].why


def test_a_load_from_nothing_waits_for_the_first_pod(tmp_path: Path) -> None:
    """Requests that come at zero pods wait at the activator, and a burst is followed at once."""
    at = "kubernetes.kubernetes_knative_service.shop/web"
    definition = f"""
version: 1
drivers: {{rate: {{kind: count, value: 40}}}}
services: {{other: {{kind: api}}}}
actions:
  read:
    rate: drivers.rate
    request:
      at: {at}
      steps:
        - {{do: call, to: service.other, wait: 100ms, send: 1, receive: 1}}
        - {{do: compute, time: 5ms}}
runtime: [{{target: {at}, ready_after: 5s}}]
load_profile:
  kind: points
  points: [[0, 0], [119, 0], [120, 1], [300, 1], [301, 6], [480, 6], [481, 0], [900, 0]]
  duration: 900
  step: 5
  repeats: false
"""
    played = play(tmp_path, service(note(max_scale="20"), concurrency=10), definition)
    pool = next(p for p in played.pools if p.address == at)
    serving = dict(zip(played.times_s, pool.serving, strict=True))
    assert serving[60] == 0
    assert serving[200] == 1, "4.2 at once over a target of 7"
    assert serving[310] == 20, "what queues at one pod asks for all there may be"
    assert serving[450] == 4, "25.2 at once"
    assert serving[600] == 0
    assert played.summary.error_rate < 0.001
