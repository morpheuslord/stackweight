"""Work that is steady asks for no more pods, nodes or instances at the peak."""

from __future__ import annotations

import functools
from pathlib import Path

import pytest
from support.kubernetes import prices

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.catalog import Catalog
from stackweight.load.definitions import compile_definitions
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.scenario.evaluator import Evaluation, Evaluator
from stackweight.scenario.model import Scenario

WEB = "kubernetes.kubernetes_deployment.shop/web"
CLUSTER = """
provider "aws" { region = "ap-south-1" }
resource "aws_eks_cluster" "shop" {
  name    = "shop"
  version = "1.35"
}
resource "aws_eks_node_group" "general" {
  cluster_name   = aws_eks_cluster.shop.name
  instance_types = ["m7i.large"]
  scaling_config {
    min_size     = 1
    desired_size = 1
    max_size     = 40
  }
}
"""
OBJECTS = """
apiVersion: apps/v1
kind: Deployment
metadata: {name: web, namespace: shop}
spec:
  selector: {matchLabels: {app: web}}
  template:
    metadata: {labels: {app: web}}
    spec:
      containers:
        - {name: web, image: x, resources: {requests: {cpu: 500m, memory: 256Mi}}}
---
apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata: {name: web, namespace: shop}
spec:
  scaleTargetRef: {apiVersion: apps/v1, kind: Deployment, name: web}
  minReplicas: 1
  maxReplicas: 60
  metrics:
    - {type: Resource, resource: {name: cpu, target: {type: Utilization, averageUtilization: 50}}}
"""
LOAD = """
version: 1
drivers:
  users: {kind: count, value: 10}
  views: {kind: rate, value: 1, per: users, every: second}
  syncs: {kind: rate, value: 1, every: second}
  peak_factor: {kind: count, value: 3}
actions:
  view: {rate: drivers.users * drivers.views, runs_on: AT, ops: {cpu_ms: 50}}
  sync: {rate: drivers.syncs, runs_on: AT, ops: {cpu_ms: 1000}}
relations:
  - {op: cpu_ms, to: AT}
MORE
load_profile: {kind: day, peak: 3PER}
"""
STEADY = ", per_action: {sync: {kind: steady}}"


@functools.cache
def evaluator(folder: Path) -> Evaluator:
    return Evaluator(Catalog.load_builtin(), prices(folder), LibraryBenchmarks.load_builtin())


def evaluated(folder: Path, files: dict[str, str], at: str, more: str, per: str) -> Evaluation:
    for name, text in files.items():
        (folder / "s" / name).parent.mkdir(parents=True, exist_ok=True)
        (folder / "s" / name).write_text(text)
    load = LOAD.replace("AT", at).replace("MORE", more).replace("PER", per)
    stack = parse_stack(folder / "s", ParseOptions())
    scenario = Scenario(name="x")
    return evaluator(folder).evaluate(stack, scenario, compile_definitions(load))


@pytest.mark.parametrize(("per", "most", "full"), [("", 18, 8), (STEADY, 10, 14 / 1.5)])
def test_pods_and_nodes_at_the_peak(tmp_path: Path, per: str, most: int, full: float) -> None:
    """Views take 0.5 CPUs on average and syncs 1; a pod is kept at 0.25, and 60 take 15.

    With ``x`` times the users the peak is ``3 * (0.5 * x + 1)`` CPUs, or ``3 * 0.5 * x + 1``.
    """
    files = {"main.tf": CLUSTER, "k8s/app.yaml": OBJECTS}
    found = evaluated(tmp_path, files, WEB, "", per)
    assert found.load is not None
    row = next(u for u in found.load.utilisation if u.dimension == "pods")
    assert (row.demand.per_s_avg, row.demand.per_s_peak) == (6, most)
    limit = next(u for u in found.load.limits if u.address == WEB)
    assert limit.instances == most
    first = next(b for b in found.load.bottlenecks if b.dimension == "pods")
    assert first.saturation_scale == pytest.approx(full, rel=0.05)
    nodes = next(u for u in found.load.utilisation if u.dimension == "nodes")
    assert nodes.demand.per_s_peak / nodes.demand.per_s_avg == pytest.approx(most / 6)
    assert found.sweep is not None
    today = min(found.sweep.points, key=lambda p: abs(p.scale - 1))
    assert today.util_peak[f"{WEB}|pods"] * 60 == pytest.approx(most, abs=1)


GROUPS = {
    "aws_autoscaling_group.app": """
resource "aws_launch_template" "app" {
  image_id      = "ami-0abcdef1234567890"
  instance_type = "m7i.large"
}
resource "aws_autoscaling_group" "app" {
  min_size         = 1
  desired_capacity = 1
  max_size         = 60
  launch_template { id = aws_launch_template.app.id }
}
""",
    "aws_ecs_service.app": """
resource "aws_ecs_task_definition" "app" {
  family                   = "app"
  requires_compatibilities = ["FARGATE"]
  network_mode             = "awsvpc"
  cpu                      = 512
  memory                   = 1024
  container_definitions    = "[]"
}
resource "aws_ecs_service" "app" {
  name            = "app"
  launch_type     = "FARGATE"
  desired_count   = 1
  task_definition = aws_ecs_task_definition.app.arn
}
""",
    "azurerm_linux_virtual_machine_scale_set.app": """
resource "azurerm_linux_virtual_machine_scale_set" "app" {
  name      = "app"
  location  = "westeurope"
  sku       = "Standard_D2s_v5"
  instances = 1
}
""",
    "azurerm_container_app.app": """
resource "azurerm_container_app" "app" {
  name = "app"
  template {
    min_replicas = 1
    max_replicas = 60
    container {
      name   = "app"
      image  = "x"
      cpu    = 0.5
      memory = "1Gi"
    }
  }
}
""",
    "google_compute_region_instance_group_manager.app": """
resource "google_compute_instance_template" "app" {
  machine_type = "e2-standard-2"
}
resource "google_compute_region_instance_group_manager" "app" {
  name        = "app"
  region      = "europe-west1"
  target_size = 1
  version { instance_template = google_compute_instance_template.app.id }
}
""",
}


@pytest.mark.parametrize("address", GROUPS)
def test_instances_of_other_groups_at_the_peak(tmp_path: Path, address: str) -> None:
    """The same work on instances of half a CPU, kept half full."""
    more = f"""runtime:
  - target: {address}
    vcpus: 0.5
    memory: 1GiB
    instances: 1
    scaling: {{min: 1, max: 60, metric: cpu, target: 50}}"""
    ready = {}
    for name, per in (("before", ""), ("after", STEADY)):
        found = evaluated(tmp_path / name, {"main.tf": GROUPS[address]}, address, more, per)
        assert found.load is not None
        limit = next(u for u in found.load.limits if u.limit == "cpu_ms_per_s")
        ready[name] = limit.instances
    assert ready == {"before": 18, "after": 10}


def test_steady_work_costs_the_same_at_every_hour(tmp_path: Path) -> None:
    """Twelve hours without views need the nodes of the syncs, and twelve busy ones more."""
    files = {"main.tf": CLUSTER, "k8s/app.yaml": OBJECTS}
    day = f"\ntime_profile: [{', '.join(['0'] * 12 + ['2'] * 12)}]"
    nodes = {}
    for name, per in (("before", ""), ("after", STEADY)):
        found = evaluated(tmp_path / name, files, WEB, day, per)
        pool = found.estimate.clusters[0].pools[0]
        nodes[name] = pool.nodes_lowest, pool.nodes_highest
    # 0 and 3 CPUs ask for 1 and 12 pods. With 1 CPU always there it is 4 and 8. Three fit a node.
    assert nodes == {"before": (1, 4), "after": (2, 3)}
