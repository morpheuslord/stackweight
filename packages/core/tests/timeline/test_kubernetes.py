"""A day on Kubernetes: pods follow the load, and nodes follow the pods.

The store's front end asks for 250m and may use 500m; its autoscaler keeps CPU at 60% of the
request, between 3 and 30 pods. A visit takes 80 ms of CPU, so one pod is worth 0.15 / 0.08 =
1.875 visits a second at the target:

    20 a second on average    10.7 pods, so 11
    60 a second at the peak   32 pods, over the maximum of 30
    6 a second at night       3.2 pods, so 4

``tests/estimate/test_kubernetes_clouds.py`` works out how the store's pods fill the nodes.
"""

from __future__ import annotations

import shutil
from pathlib import Path

import pytest
from support.kubernetes import STACKS, prices

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.catalog import Catalog
from stackweight.kubernetes.choice import ClusterChoice
from stackweight.load.definitions import compile_definitions
from stackweight.load.drivers import LoadInputs
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.scenario.evaluator import Evaluation, Evaluator
from stackweight.scenario.model import Scenario
from stackweight.timeline.result import PoolSeries, Timeline
from stackweight.timeline.schema import LoadProfileDef

FRONTEND = "kubernetes.kubernetes_deployment.store/frontend"
NODES = {
    "eks": ("aws", "aws_eks_node_group.general"),
    "gke": ("gcp", "google_container_node_pool.general"),
    "aks": ("azure", "azurerm_kubernetes_cluster.store"),
}
VISITS = """
version: 1
drivers: {{visits: {{kind: rate, value: {rate}, every: second}}}}
actions:
  browse:
    rate: drivers.visits
    request:
      at: {at}
      steps: [{{do: compute, time: 80ms}}]
"""
DAY = LoadProfileDef.model_validate({"kind": "day", "peak": 3})


def play(
    tmp_path: Path, cloud: str = "eks", *, rate: float = 20, changes: dict[str, str] | None = None
) -> Evaluation:
    """Play a day whose busiest hour has three times the average load."""
    source, root = STACKS / "clouds", tmp_path / cloud
    shutil.copytree(source / "base", root / "k8s" / "base")
    shutil.copytree(source / "overlays" / cloud, root / "k8s" / "overlays" / cloud)
    shutil.copytree(source / "terraform" / cloud, root / "terraform")
    for old, new in (changes or {}).items():
        for file in (root / "terraform" / "main.tf", root / "k8s" / "base" / "services.yaml"):
            file.write_text(file.read_text().replace(old, new))
    evaluator = Evaluator(
        Catalog.load_builtin(),
        prices(tmp_path, NODES[cloud][0]),
        LibraryBenchmarks.load_builtin(),
    )
    return evaluator.evaluate(
        parse_stack(root, ParseOptions()),
        Scenario(name="day", load_inputs=LoadInputs(load_profile=DAY)),
        compile_definitions(VISITS.format(rate=rate, at=FRONTEND)),
        with_sweep=False,
    )


def test_hardware_of_ones_own_is_there_all_day(tmp_path: Path) -> None:
    """Machines that stand in a rack are not started for the evening and returned at night."""
    root = tmp_path / "own"
    shutil.copytree(STACKS / "clouds" / "base", root)
    choice = ClusterChoice.model_validate(
        {"cloud": "own", "node_cpu": 4, "node_memory_gib": 16, "node_monthly_usd": 30}
    )
    catalog, source = Catalog.load_builtin(), prices(tmp_path)
    found = Evaluator(catalog, source, LibraryBenchmarks.load_builtin()).evaluate(
        parse_stack(root, ParseOptions(clusters={"": choice})),
        Scenario(name="day", load_inputs=LoadInputs(load_profile=DAY)),
        compile_definitions(VISITS.format(rate=20, at=FRONTEND)),
        with_sweep=False,
    )
    nodes = pool(found.timeline, "kubernetes.kubernetes_cluster.cluster#nodes")
    # 30 front ends at the peak ask for 7.5 of the 10.95 cores, on machines of 3.9.
    assert set(nodes.serving) == {3}
    assert found.timeline is not None and found.timeline.cost is not None
    assert found.timeline.cost.usd_per_month == 4 * 30


def pool(timeline: Timeline | None, address: str) -> PoolSeries:
    assert timeline is not None
    return next(p for p in timeline.pools if p.address == address)


@pytest.mark.follows("aws_eks_node_group: nodes")
@pytest.mark.parametrize("cloud", NODES)
def test_nodes_grow_and_shrink_with_the_pods(tmp_path: Path, cloud: str) -> None:
    timeline = play(tmp_path, cloud).timeline
    assert timeline is not None
    pods, nodes = pool(timeline, FRONTEND), pool(timeline, NODES[cloud][1])
    assert (min(pods.serving), max(pods.serving)) == (4, 30)
    assert nodes.scales_by == "cluster autoscaler"
    # Three would hold the pods of the night. More stay, because the autoscaler only takes nodes
    # that are less than half full: they ask for 52% of five nodes on EKS, and on GKE, whose nodes
    # keep less for themselves, for 49% of five and 60% of four.
    fewest = 4 if cloud == "gke" else 5
    assert min(nodes.serving) == fewest
    assert max(nodes.serving) == 7
    # The day starts with what the evening left: the nodes go once they are half empty.
    night = nodes.serving.index(fewest)
    busiest = nodes.serving.index(7, night)
    assert pods.serving[busiest] >= 25
    assert pods.serving[night] < 12, "nodes nobody needs are given back"
    assert timeline.summary.failed == 0


def test_a_pod_waits_for_its_node(tmp_path: Path) -> None:
    """A node takes minutes to start, so the pods that need one serve later than asked for."""
    timeline = play(tmp_path).timeline
    pods, nodes = pool(timeline, FRONTEND), pool(timeline, NODES["eks"][1])
    late = [i for i, (a, b) in enumerate(zip(pods.serving, pods.paid, strict=True)) if a < b]
    starting = [i for i, (a, b) in enumerate(zip(nodes.serving, nodes.paid, strict=True)) if a < b]
    assert set(late) & set(starting)


def test_the_cost_follows_the_nodes_of_the_day(tmp_path: Path) -> None:
    found = play(tmp_path)
    assert found.timeline is not None and found.timeline.cost is not None
    cost, address = found.timeline.cost, NODES["eks"][1]
    nodes = pool(found.timeline, address)
    average = cost.average_instances[address]
    assert average == pytest.approx(sum(nodes.paid) / len(nodes.paid), rel=0.05)
    node = 0.10605 * 730 + 20 * 0.0912  # an m7i.large for a month and its 20 GB disk
    steady = found.estimate
    others = float(steady.totals.total_usd)
    others -= sum(float(p.monthly_usd or 0) for c in steady.clusters for p in c.pools)
    assert float(cost.usd_per_month or 0) == pytest.approx(others + average * node, abs=0.5)
    night, day = ((others + n * node) / 730 for n in (5, 7))
    assert [float(min(cost.usd)), float(max(cost.usd))] == pytest.approx([night, day], rel=0.01)


def test_a_pool_that_cannot_grow_leaves_pods_waiting(tmp_path: Path) -> None:
    timeline = play(tmp_path, changes={"max_size     = 20": "max_size     = 5"}).timeline
    assert timeline is not None
    pods, nodes = pool(timeline, FRONTEND), pool(timeline, NODES["eks"][1])
    assert max(nodes.paid) == 5
    assert max(pods.paid) == 30 > max(pods.serving)
    found = next(f for f in timeline.findings if f.address == NODES["eks"][1])
    assert found.kind == "at_most_instances"
    assert "at its maximum of 5 nodes" in found.message
    assert "the pods need up to 7" in found.message


def test_the_fix_gives_the_pods_their_nodes_too(tmp_path: Path) -> None:
    changes = {"max_size     = 20": "max_size     = 5", "maxReplicas: 30": "maxReplicas: 24"}
    timeline = play(tmp_path, rate=60, changes=changes).timeline
    assert timeline is not None
    broken = next(f for f in timeline.findings if f.address == FRONTEND and f.severity == "breaks")
    best = broken.fixes[0]
    assert "let it grow to 48 pods, and aws_eks_node_group.general to 9 nodes" in best.do
    assert best.holds
    assert best.usd_per_month is not None and best.usd_per_month > 0


def test_steady_response_times_use_the_pods_the_autoscaler_runs(tmp_path: Path) -> None:
    load = play(tmp_path).load
    assert load is not None
    (use,) = [u for u in load.limits if u.address == FRONTEND]
    # 20 a second at 80 ms on 11 pods of half a core, whatever the manifest's replicas say.
    assert use.use_average == pytest.approx(1.6 / 5.5)
    assert all(a.mean_ms is not None for a in load.latency)


def test_nodes_of_unknown_size_are_named(tmp_path: Path) -> None:
    timeline = play(tmp_path, changes={'["m7i.large"]': '["x9.unheard"]'}).timeline
    assert timeline is not None
    assert max(pool(timeline, FRONTEND).serving) == 30
    gap = next(g for g in timeline.gaps if g[1] == "nodes")
    assert "no published size for x9.unheard" in gap[2]


def test_a_node_takes_as_long_as_the_definition_says(tmp_path: Path) -> None:
    """Without it a machine takes two minutes, the figure of AWS's own example."""
    source = STACKS / "clouds"
    shutil.copytree(source / "base", tmp_path / "s" / "k8s" / "base")
    shutil.copytree(source / "overlays" / "eks", tmp_path / "s" / "k8s" / "overlays" / "eks")
    shutil.copytree(source / "terraform" / "eks", tmp_path / "s" / "terraform")
    evaluator = Evaluator(
        Catalog.load_builtin(), prices(tmp_path, "aws"), LibraryBenchmarks.load_builtin()
    )
    stack = parse_stack(tmp_path / "s", ParseOptions())
    spike = {"kind": "spike", "to": 3, "at": 600, "rise": 60, "hold": 1800, "duration": 3600}
    starting = []
    for more in ("", f"runtime: [{{target: {NODES['eks'][1]}, ready_after: 5m}}]\n"):
        found = evaluator.evaluate(
            stack,
            Scenario(
                name="x", load_inputs=LoadInputs(load_profile=LoadProfileDef.model_validate(spike))
            ),
            compile_definitions(VISITS.format(rate=20, at=FRONTEND) + more),
            with_sweep=False,
        )
        nodes = pool(found.timeline, NODES["eks"][1])
        assert found.timeline is not None
        step = found.timeline.times_s[1]
        asked = next(n for n, paid in enumerate(nodes.paid) if paid > nodes.paid[0])
        there = next(n for n, ready in enumerate(nodes.serving) if ready > nodes.serving[0])
        # A point has the most nodes paid for and the fewest that serve: the first may be up to a
        # point early and the second up to a point late.
        starting.append(((there - asked - 1) * step, step))
    (usual, step), (slow, _) = starting
    assert usual == pytest.approx(130, abs=step)
    assert slow == pytest.approx(310, abs=step)


MAILER = """
apiVersion: apps/v1
kind: Deployment
metadata: {name: mailer, namespace: shop}
spec:
  selector: {matchLabels: {app: mailer}}
  template:
    metadata: {labels: {app: mailer}}
    spec:
      containers:
        - name: mailer
          image: registry.example.com/shop/mailer:1.4
          resources: {requests: {cpu: 250m, memory: 256Mi}}
---
apiVersion: keda.sh/v1alpha1
kind: ScaledObject
metadata: {name: mailer, namespace: shop}
spec:
  scaleTargetRef: {name: mailer}
  minReplicaCount: 0
  maxReplicaCount: 30
  triggers:
    - type: aws-sqs-queue
      metadata:
        queueURL: https://sqs.eu-west-1.amazonaws.com/123456789012/mails
        queueLength: "20"
        awsRegion: eu-west-1
"""
MAILS = """
version: 1
drivers: {mails: {kind: rate, value: 2, every: second}}
actions:
  send:
    rate: drivers.mails
    runs_on: kubernetes.kubernetes_deployment.shop/mailer
    request:
      steps:
        - {do: queue_message, to: aws_sqs_queue.mails}
        - {do: compute, time: 25ms}
runtime:
  - {target: kubernetes.kubernetes_deployment.shop/mailer, concurrency: 4}
"""


def test_pods_that_go_to_none_have_one_for_steady_work(tmp_path: Path) -> None:
    """Divided by hardly any pod, the work was a billion requests at once and took all memory."""
    root = tmp_path / "shop"
    (root / "k8s").mkdir(parents=True)
    (root / "k8s" / "worker.yaml").write_text(MAILER)
    (root / "main.tf").write_text(
        'provider "aws" {\n  region = "eu-west-1"\n}\n'
        'resource "aws_sqs_queue" "mails" {\n  name = "mails"\n}\n'
    )
    choice = ClusterChoice(service="eks", region="eu-west-1", node_type="m6i.large")
    evaluator = Evaluator(
        Catalog.load_builtin(), prices(tmp_path), LibraryBenchmarks.load_builtin()
    )
    load = evaluator.evaluate(
        parse_stack(root, ParseOptions(clusters={"": choice})),
        Scenario(name="mails"),
        compile_definitions(MAILS),
        with_sweep=False,
    ).load
    assert load is not None
    # 2 a second of 25 ms are 5% of a CPU, and one pod asks for a quarter of one.
    cpu = next(u for u in load.limits if u.limit == "cpu_ms_per_s")
    assert (cpu.use_average, cpu.use_peak) == (pytest.approx(0.2),) * 2
    assert all(e.p95_ms is not None for e in load.latency)
