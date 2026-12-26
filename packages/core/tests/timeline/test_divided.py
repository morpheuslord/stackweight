"""One action whose requests go to several groups: their mix, and what happens when one fails."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import pytest
from support.divided import (
    BLUE,
    GREEN,
    definition,
    evaluated,
    played,
    slowest,
    standby,
    weighted,
)

from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.scenario.evaluator import Evaluation
from stackweight.timeline.parts import mixed_quantiles
from stackweight.timeline.result import ActionSeries
from stackweight.timeline.steady import ActionLatency


def latency(found: Evaluation) -> ActionLatency:
    assert found.load is not None
    return next(entry for entry in found.load.latency if entry.load == "average")


def series(found: Evaluation) -> ActionSeries:
    assert found.timeline is not None
    return next(a for a in found.timeline.actions if a.action == "shop")


def flat(*events: dict[str, Any]) -> dict[str, Any]:
    return {"kind": "steady", "events": list(events)}


def within(use_times: list[tuple[float, float]], level: float) -> float:
    """Return a percentile of a mix of exponential times, given (share, average) of each."""
    low, high = 0.0, 1e4
    for _ in range(80):
        middle = (low + high) / 2
        if sum(s * (1 - math.exp(-middle / mean)) for s, mean in use_times) < level:
            low = middle
        else:
            high = middle
    return high


@pytest.mark.parametrize(
    ("per_s", "weights"),
    [(60, (90, 10)), (118, (90, 10)), (100, (90, 10)), (100, (20, 80)), (120, (60, 40))],
)
def test_the_time_of_a_mix_is_that_of_the_requests_played_one_by_one(
    per_s: float, weights: tuple[int, int]
) -> None:
    """Each group is one server with exponential work: exact by hand, and played as a check."""
    work = 0.008
    shares = [w / 100 for w in weights]
    found = latency(evaluated(weighted(weights=weights), definition(per_s, work * 1000)))
    means = [1000 * work / (1 - per_s * s * work) for s in shares]
    exact = list(zip(shares, means, strict=True))
    times = played(per_s, [(s, 1, work) for s in shares])
    overhead = found.mean_ms - sum(s * m for s, m in exact)
    assert 0 <= overhead < 6  # the balancer's own time and the network
    assert 1000 * sum(times) / len(times) == pytest.approx(found.mean_ms - overhead, rel=0.04)
    for level, figure in ((0.5, found.p50_ms), (0.95, found.p95_ms), (0.99, found.p99_ms)):
        assert within(exact, level) == pytest.approx(1000 * slowest(times, level), rel=0.05)
        assert figure - overhead == pytest.approx(within(exact, level), rel=0.04)
    assert [r.share for r in found.routes] == pytest.approx(shares)
    assert [r.mean_ms - overhead for r in found.routes] == pytest.approx(means, rel=0.02)


def test_a_mix_over_time_is_the_same_mix() -> None:
    found = evaluated(weighted(), definition(100, 8, load_profile=flat()))
    steady, shown = latency(found), series(found)
    middle = len(shown.p95_ms) // 2
    assert shown.p95_ms[middle] == pytest.approx(steady.p95_ms, rel=0.03)
    assert shown.p50_ms[middle] == pytest.approx(steady.p50_ms, rel=0.03)
    assert [r.attempts_per_s[middle] for r in shown.routes] == pytest.approx([90, 10])


def test_a_mix_is_no_average_of_percentiles() -> None:
    fast = (0.9, 10.0, 100.0, (6.93, 29.96, 46.05))
    slow = (0.1, 400.0, 160_000.0, (277.3, 1198.3, 1842.1))
    half, p95, p99 = mixed_quantiles([fast, slow], [0.5, 0.95, 0.99])
    assert [half, p95, p99] == pytest.approx(
        [within([(0.9, 10.0), (0.1, 400.0)], level) for level in (0.5, 0.95, 0.99)], rel=0.03
    )
    averaged = 0.9 * 29.96 + 0.1 * 1198.3
    assert p95 > 1.7 * averaged


def test_every_group_has_a_load_and_a_limit_of_its_own() -> None:
    found = evaluated(weighted(), definition(200, 8))
    assert found.load is not None
    use = {
        row.address: row.use_average
        for row in found.load.limits
        if row.address.startswith((BLUE, GREEN)) and "cpu" in row.limit.lower()
    }
    # 180 and 20 a second at 8 ms on one CPU each.
    assert use[f"{BLUE}[0]"] == pytest.approx(1.44, rel=0.01)
    assert use[f"{GREEN}[0]"] == pytest.approx(0.16, rel=0.01)


def test_weighted_target_groups_keep_sending_to_a_dead_one() -> None:
    """AWS: when a target group of a weighted rule has no healthy target, nothing fails over."""
    event = {"target": GREEN, "at": "20m", "lasts": "10m", "capacity": 0}
    found = evaluated(weighted(), definition(50, 8, load_profile=flat(event)))
    shown = series(found)
    worst = max(shown.error_rate)
    assert worst == pytest.approx(0.1, abs=0.005)
    blue = next(r for r in shown.routes if r.to.startswith(BLUE))
    assert max(blue.attempts_per_s) == pytest.approx(45, rel=0.01)


def test_a_standby_takes_over_and_gives_back() -> None:
    event = {"target": BLUE, "at": "20m", "lasts": "10m", "capacity": 0}
    document = definition(50, 8, load_profile=flat(event))
    document["actions"]["shop"]["request"]["url"] = "http://app.example.com/"
    found = evaluated(standby(), document)
    assert found.timeline is not None
    shown = series(found)
    first, second = shown.routes
    assert (first.to[: len(BLUE)], second.to[: len(GREEN)]) == (BLUE, GREEN)
    assert second.attempts_per_s[0] == pytest.approx(0, abs=1e-4)
    assert max(second.attempts_per_s) == pytest.approx(50, rel=0.02)
    assert second.attempts_per_s[-1] == pytest.approx(0, abs=1e-4)
    # Requests are lost until three checks, 30 s apart, have failed and callers ask for the name
    # again: 2.5 x 30 s and half of the record's 30 s.
    times = found.timeline.times_s
    lost = [t for t, rate in zip(times, shown.error_rate, strict=True) if rate > 0.5]
    assert lost[-1] - lost[0] == pytest.approx(90, abs=15)
    assert latency(found).routes[1].share == 0


def test_an_action_with_one_group_has_no_routes() -> None:
    document = definition(50, 8)
    document["actions"]["shop"]["request"] |= {"at": BLUE}
    del document["actions"]["shop"]["request"]["url"]
    assert latency(evaluated(weighted(), document)).routes == []


HTTP_ROUTE = """
apiVersion: apps/v1
kind: Deployment
metadata: {{name: web, namespace: shop}}
spec:
  replicas: 2
  selector: {{matchLabels: {{app: web}}}}
  template:
    metadata: {{labels: {{app: web}}}}
    spec:
      containers:
        - {{name: web, image: web, resources: {{requests: {{cpu: "1", memory: 1Gi}}}}}}
---
apiVersion: apps/v1
kind: Deployment
metadata: {{name: next, namespace: shop}}
spec:
  replicas: 1
  selector: {{matchLabels: {{app: next}}}}
  template:
    metadata: {{labels: {{app: next}}}}
    spec:
      containers:
        - {{name: next, image: web, resources: {{requests: {{cpu: "1", memory: 1Gi}}}}}}
---
apiVersion: v1
kind: Service
metadata: {{name: web, namespace: shop}}
spec: {{selector: {{app: web}}, ports: [{{port: 80}}]}}
---
apiVersion: v1
kind: Service
metadata: {{name: next, namespace: shop}}
spec: {{selector: {{app: next}}, ports: [{{port: 80}}]}}
---
apiVersion: gateway.networking.k8s.io/v1
kind: Gateway
metadata: {{name: gw, namespace: shop}}
spec: {{gatewayClassName: x, listeners: [{{name: http, port: 80, protocol: HTTP}}]}}
---
apiVersion: gateway.networking.k8s.io/v1
kind: HTTPRoute
metadata: {{name: r, namespace: shop}}
spec:
  parentRefs: [{{name: gw}}]
  rules:
    - backendRefs: [{{name: web, port: 80}}]
      filters:
        - type: RequestMirror
          requestMirror: {{backendRef: {{name: next, port: 80}}{percent}}}
"""


def mirrored(tmp_path: Path, percent: str) -> Evaluation:
    (tmp_path / "app.yaml").write_text(HTTP_ROUTE.format(percent=percent), encoding="utf-8")
    document = definition(100, 8)
    document["runtime"] = []
    document["actions"]["shop"]["request"]["steps"].append(
        {"do": "call", "to": "service.other", "wait": "50ms", "send": 100, "receive": 100}
    )
    document["services"] = {"other": {"kind": "api"}}
    return evaluated(parse_stack(tmp_path, ParseOptions()), document)


@pytest.mark.parametrize(("percent", "share"), [("", 1.0), (", percent: 25", 0.25)])
def test_a_mirror_loads_the_shadow_and_nobody_waits_for_it(
    tmp_path: Path, percent: str, share: float
) -> None:
    found = mirrored(tmp_path, percent)
    assert found.load is not None
    web, copy = latency(found).routes
    assert (web.share, web.is_copy, copy.is_copy) == (1.0, False, True)
    assert copy.share == pytest.approx(share)
    assert latency(found).per_s == pytest.approx(100)
    assert latency(found).mean_ms == pytest.approx(web.mean_ms)
    # One CPU each: 100 x 8 ms over two pods, and the copies on one.
    use = {row.address: row.use_average for row in found.load.limits if "cpu" in row.limit}
    by_name = {address.rpartition("/")[2]: value for address, value in use.items()}
    assert by_name["next"] == pytest.approx(2 * share * by_name["web"], rel=0.02)
