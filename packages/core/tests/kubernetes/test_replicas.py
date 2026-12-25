"""How many pods run at a load, and how often jobs run."""

from __future__ import annotations

from typing import Any

import pytest

from stackweight.kubernetes.replicas import Pods, Use, job_pods, pods_at
from stackweight.kubernetes.schedule import runs_per_month
from stackweight.models.values import Unknown

SCALED: dict[str, Any] = {
    "replicas": 3,
    "scaled_by": "kubernetes_horizontal_pod_autoscaler.shop/web",
    "min_replicas": 3,
    "max_replicas": 20,
    "pod_cpu_request": 0.25,
    "pod_memory_request_gib": 0.5,
    "scaling_metrics": [{"kind": "cpu_utilization", "value": 65}],
}


def pods(attributes: dict[str, Any], use: Use) -> Pods:
    found = pods_at(attributes, use)
    assert isinstance(found, Pods)
    return found


def test_fixed_replicas_ignore_the_load() -> None:
    assert pods({"replicas": 4}, Use(cpu=100)).count == 4
    assert pods({}, Use()).count == 1


def test_autoscaler_keeps_use_at_its_target() -> None:
    # 2.6 cores at 65% of 250m each: 2.6 / 0.1625 = 16 pods.
    assert pods(SCALED, Use(cpu=2.6)).count == 16
    assert pods(SCALED, Use(cpu=0.0)).count == 3
    most = pods(SCALED, Use(cpu=100))
    assert (most.count, most.high) == (20, 20)
    assert most.wanted > 600


def test_largest_metric_wins() -> None:
    both = [
        {"kind": "cpu_utilization", "value": 65},
        {"kind": "memory_utilization", "value": 80},
    ]
    found = pods(SCALED | {"scaling_metrics": both}, Use(cpu=0.5, memory_gib=4.0))
    assert found.count == 10  # 4 GiB / 0.4 GiB


def test_metric_the_load_cannot_move_is_named() -> None:
    odd = [{"kind": "external", "name": "sun_height", "value": 3}]
    found = pods(SCALED | {"scaling_metrics": odd}, Use(cpu=9))
    assert found.count == 3
    assert "sun_height" in (found.note or "")


def test_unknown_limits_stay_unknown() -> None:
    hole = Unknown.of("set by a template value")
    assert isinstance(pods_at(SCALED | {"max_replicas": hole}, Use()), Unknown)
    assert isinstance(pods_at({"replicas": hole}, Use()), Unknown)


@pytest.mark.parametrize(
    ("schedule", "runs"),
    [
        ("30 2 * * *", 365 / 12),
        ("*/5 * * * *", 365 * 288 / 12),
        ("0 9-17 * * MON-FRI", 261 * 9 / 12),
        ("0 0 1 jan,jul *", 2 / 12),
        ("@hourly", 365 * 24 / 12),
        ("CRON_TZ=Asia/Kolkata 0 6 * * *", 365 / 12),
        ("0 0 13 * 5", (12 + 53 - 1) / 12),  # the 13th or a Friday; one day in 2027 is both
        ("0 0 * *", None),
        ("61 * * * *", None),
        ("*/0 * * * *", None),
        ("99999999999 * * * *", None),
    ],
)
def test_runs_per_month(schedule: str, runs: float | None) -> None:
    found = runs_per_month(schedule)
    assert found == (pytest.approx(runs) if runs is not None else None)


def test_job_pods_need_the_length_of_a_run() -> None:
    nightly = {"schedule": "0 0 * * *"}
    why = job_pods(nightly, None)
    assert isinstance(why, str)
    assert "run_minutes" in why
    assert job_pods(nightly, 24 * 60) == pytest.approx(1.0, rel=1e-3)
    assert job_pods(nightly | {"suspended": True}, None) == 0.0
    assert isinstance(job_pods({}, 5), str)
