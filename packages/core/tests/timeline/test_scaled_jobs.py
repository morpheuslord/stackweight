"""KEDA's ScaledJob: a Job for so many messages, against one played message by message."""

from __future__ import annotations

import random
from pathlib import Path

import pytest
from support.played import play, pool_of
from support.scaled_jobs import ScaledJob, average
from support.scaling_cases import read_scaling

from stackweight.timeline.jobs import batches
from stackweight.timeline.scaling import Jobs, Scaling

KIND = "kubernetes_scaled_job"
AT = f"kubernetes.{KIND}.shop/worker"


def manifest(more: str = "", trigger: str = "") -> str:
    given = trigger or "type: aws-sqs-queue, metadata: {queueURL: https://sqs/x, queueLength: '1'}"
    return f"""
apiVersion: keda.sh/v1alpha1
kind: ScaledJob
metadata: {{name: worker, namespace: shop}}
spec:
  jobTargetRef:
    template:
      spec:
        restartPolicy: Never
        containers:
          - name: worker
            image: shop/worker:1
            resources: {{requests: {{cpu: 500m, memory: 256Mi}}}}
{more}  triggers: [{{{given}}}]
"""


def definition(rate: float, work_s: float, hours: float = 6) -> str:
    return f"""
version: 1
drivers: {{rate: {{kind: count, value: {rate}}}}}
services: {{other: {{kind: api}}}}
actions:
  work:
    rate: drivers.rate
    runs_on: {AT}
    request:
      steps: [{{do: call, to: service.other, wait: {work_s}s, send: 1, receive: 1}}]
runtime: [{{target: {AT}, ready_after: 20s}}]
load_profile: {{kind: steady, duration: {hours}h, step: 30s}}
clients: {{timeout: 24h}}
"""


def read(folder: Path, text: str) -> Scaling:
    return read_scaling(folder, {"yaml": text}, KIND)


def test_the_object_is_read_with_its_defaults(tmp_path: Path) -> None:
    usual = read(tmp_path / "a", manifest())
    assert (usual.name, usual.min, usual.max, usual.period) == ("KEDA jobs", 0, 100, 30)
    assert (usual.metric, usual.target, usual.jobs) == ("backlog", 1, Jobs())
    more = """  pollingInterval: 10
  minReplicaCount: 2
  maxReplicaCount: 40
  scalingStrategy:
    strategy: custom
    customScalingQueueLengthDeduction: 1
    customScalingRunningJobPercentage: "0.5"
"""
    own = read(tmp_path / "b", manifest(more, "type: redis, metadata: {listLength: '4'}"))
    assert (own.min, own.max, own.period, own.metric) == (2, 40, 10, "queue")
    assert own.jobs == Jobs("custom", deduction=1, share=0.5, each=4)
    clock = "type: cron, metadata: {start: 0 8 * * *, end: 0 9 * * *, desiredReplicas: '3'}"
    named = read(tmp_path / "c", manifest(trigger=clock))
    assert not named.acts
    assert "cron" in named.unread[0].why


@pytest.mark.parametrize(
    ("strategy", "messages", "running", "pending", "starts"),
    [
        ("default", 10, 0, 0, 3),
        ("default", 10, 1, 0, 2),
        ("accurate", 2, 2, 1, 1),
        ("eager", 6, 1, 0, 2),
    ],
)
def test_the_table_of_the_documentation(
    strategy: str, messages: float, running: float, pending: float, starts: float
) -> None:
    """Rows of the ScaledJob specification with a maximum of 3 and one message for a Job."""
    jobs = Jobs(strategy)  # type: ignore[arg-type]
    assert jobs.starts(min(messages, 3), running, pending, 3) == starts
    real = ScaledJob(strategy=strategy, most=3)
    assert real.starts(int(messages), int(running), int(pending)) == starts


def test_messages_that_come_by_chance_need_more_jobs_than_their_average() -> None:
    assert batches(0.3, 1) == pytest.approx(0.3)
    assert batches(0.3, 10) == pytest.approx(1 - 2.718281828**-0.3, rel=1e-6)
    assert batches(400, 4) == pytest.approx(100.375)


CASES = {
    "one for each": (ScaledJob(), 0.1),
    "short work": (ScaledJob(work_s=5), 0.5),
    "long work": (ScaledJob(work_s=600, poll=10), 0.05),
    "messages in work are not counted": (ScaledJob(counts_taken=False), 0.1),
    "accurate, messages in work are not counted": (
        ScaledJob(strategy="accurate", counts_taken=False), 0.1),
    "ten for each": (ScaledJob(target=10, work_s=8), 0.5),
    "near the maximum": (ScaledJob(most=10), 0.09),
    "some are always there": (ScaledJob(least=3), 0.1),
}  # fmt: skip


@pytest.mark.follows("kubernetes_scaled_job: Jobs for messages")
@pytest.mark.parametrize("name", CASES)
def test_pods_and_messages_are_those_of_the_real_one(name: str, tmp_path: Path) -> None:
    job, rate = CASES[name]
    real = average(job, rate, 12 * 3600)
    counted = "true" if job.counts_taken else "false"
    more = (
        f"  pollingInterval: {job.poll:g}\n  minReplicaCount: {job.least}\n"
        f"  maxReplicaCount: {job.most}\n  scalingStrategy: {{strategy: {job.strategy}}}\n"
    )
    trigger = (
        f"type: aws-sqs-queue, metadata: {{queueURL: x, queueLength: '{job.target:g}', "
        f"scaleOnInFlight: '{counted}'}}"
    )
    found = play(tmp_path, manifest(more, trigger), definition(rate, job.work_s))
    pool = pool_of(found, "shop/worker")
    pods = sum(pool.paid) / len(pool.paid)
    assert pods == pytest.approx(real.pods, rel=0.1)
    assert pool.waiting is not None
    messages = sum(pool.waiting) / len(pool.waiting)
    assert messages == pytest.approx(real.messages, rel=0.15)


def test_a_burst_fills_up_to_the_maximum_and_leaves_nothing_behind(tmp_path: Path) -> None:
    """Ten times the messages for ten minutes: the Jobs of the maximum work them off."""
    job = ScaledJob(most=30)
    runs = []
    for seed in range(8):
        job.rng = random.Random(seed)
        runs.append(job.run(lambda t: 1.0 if 3600 <= t < 4200 else 0.1, 1.0, 7200))
    pods, messages = (sum(v) / len(runs) for v in zip(*((r.pods, r.messages) for r in runs),
                                                      strict=True))  # fmt: skip
    steady = "load_profile: {kind: steady, duration: 2h, step: 30s}"
    burst = """load_profile:
  kind: points
  points: [[0, 1], [3599, 1], [3600, 10], [4199, 10], [4200, 1], [7200, 1]]
  duration: 7200
  step: 30
  repeats: false"""
    given = definition(0.1, 60, 2).replace(steady, burst)
    assert "points" in given
    pool = pool_of(play(tmp_path, manifest("  maxReplicaCount: 30\n"), given), "shop/worker")
    # Thirty at most, less those whose places wait for the next look.
    full = job.run(lambda _: 1.0, 1.0, 3 * 3600).pods
    assert max(pool.paid[130:180]) == pytest.approx(full, rel=0.05)
    assert pool.waiting is not None
    assert sum(pool.paid) / len(pool.paid) == pytest.approx(pods, rel=0.1)
    assert sum(pool.waiting) / len(pool.waiting) == pytest.approx(messages, rel=0.15)
    assert pool.paid[-1] == pytest.approx(8, rel=0.05)
