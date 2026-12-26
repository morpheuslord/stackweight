"""How the nodes of a cluster come and go: each autoscaler's times, and what holds pods or nodes."""

from __future__ import annotations

import math
from collections import deque
from pathlib import Path

import pytest
from support.kubernetes import prices
from support.played import play, pool_of
from support.scaling_cases import links_of

from stackweight.kubernetes.fitting import Fitter
from stackweight.timeline.facts import value_of
from stackweight.timeline.infra import read_group
from stackweight.timeline.model import NodeModel
from stackweight.timeline.nodes import ClusterNodes, Habits, _habits, _unlike_here
from stackweight.timeline.rules import scaling_of
from stackweight.timeline.scaler import Scaler

WEB = "kubernetes.kubernetes_deployment.shop/web"
SPARE = "kubernetes.kubernetes_deployment.shop/spare"
CLUSTER = """
provider "aws" { region = "ap-south-1" }
resource "aws_eks_cluster" "shop" {
  name    = "shop"
  version = "1.35"
}
"""
GROUP = """
resource "aws_eks_node_group" "general" {
  cluster_name   = aws_eks_cluster.shop.name
  instance_types = ["m7i.large"]
  scaling_config {
    min_size     = 1
    desired_size = 1
    max_size     = 9
  }
}
"""
NODE_POOL = """
apiVersion: karpenter.sh/v1
kind: NodePool
metadata: {name: general}
spec:
  template:
    spec:
      nodeClassRef: {group: karpenter.k8s.aws, kind: EC2NodeClass, name: usual}
      requirements: [{key: node.kubernetes.io/instance-type, operator: In, values: [m7i.large]}]
"""


def deployment(name: str = "web", count: int = 1, more: str = "", notes: str = "") -> str:
    """Return a workload whose pods ask for 0.8 CPUs: two fit on a node of 1.93."""
    return f"""---
apiVersion: apps/v1
kind: Deployment
metadata: {{name: {name}, namespace: shop}}
spec:
  replicas: {count}
  selector: {{matchLabels: {{app: {name}}}}}
  template:
    metadata: {{labels: {{app: {name}}}, annotations: {{{notes}}}}}
    spec:
      {more or "restartPolicy: Always"}
      containers:
        - name: {name}
          image: registry.example.com/{name}:1
          resources: {{requests: {{cpu: 800m, memory: 256Mi}}}}
"""


def nodes_of(folder: Path, objects: str, *, group: bool = True, count: int = 1) -> ClusterNodes:
    """Return the nodes of the cluster at one pod, with ``count`` nodes there."""
    links = links_of(folder / "s", {"main.tf": CLUSTER + (GROUP if group else ""),
                                    "k8s/app.yaml": objects})  # fmt: skip
    fitter = Fitter(links.graph, prices(folder))
    prepared = fitter.clusters[0]
    assert [p for p in prepared.problems if p] == []
    pods = {w.address: int(w.attributes.get("replicas", 1)) for w in prepared.workloads}
    model = NodeModel(fitter, 0, 0, len(prepared.pools), pods, {WEB: 0})
    told = next((f for w in prepared.workloads if (f := w.attributes.get("autoscaler_flags"))), {})
    pool = prepared.pools[0]
    return ClusterNodes(
        model, [9], [0 if pool.rules is not None else 1], [120.0], [count],
        [_habits(prepared.cluster.attributes, pool, told)], pods=pods, needed=[count],
        launching=[deque()], unneeded=[None], added=[-math.inf],
        gone=[-math.inf],
        first={w.address: p for w in prepared.workloads if (p := w.attributes.get("priority"))},
    )  # fmt: skip


def after(nodes: ClusterNodes, pods: int, seconds: int, step: int = 10) -> list[int]:
    """Ask for ``pods`` from second 0 on and return the nodes at the end of every step."""
    out = []
    for now in range(0, seconds + 1, step):
        nodes.arrive(now)
        nodes.want(WEB, pods)
        nodes.settle(now)
        out.append(nodes.ready[0])
    return out


def test_an_autoscaler_takes_one_node_a_look_after_ten_minutes(tmp_path: Path) -> None:
    nodes = nodes_of(tmp_path, deployment(), count=6)
    counts = after(nodes, 1, 700)
    assert counts[59] == 6
    assert counts[60:66] == [5, 4, 3, 2, 1, 1], "one that has pods to move at a time"


def test_nodes_that_are_half_full_stay(tmp_path: Path) -> None:
    """Six pods fit on three nodes, but on five the nodes are more than half full."""
    asked = 6 * 0.8 + 2 * 0.1  # with both pods of CoreDNS
    each = 0.05  # the network agent of every node
    assert asked / 5 + each > 1.93 / 2 > asked / 6 + each
    nodes = nodes_of(tmp_path, deployment(count=6), count=9)
    assert after(nodes, 6, 1500)[-1] == 5
    # The same when an hour passes at once, because every node that goes leaves the others fuller.
    assert after(nodes_of(tmp_path / "b", deployment(count=6), count=9), 6, 7200, 3600)[-1] == 5


def test_nodes_that_were_just_added_keep_the_others(tmp_path: Path) -> None:
    flags = """      containers:
        - name: cluster-autoscaler
          image: registry.k8s.io/autoscaling/cluster-autoscaler:v1.35.0
          command: [./cluster-autoscaler, --scale-down-unneeded-time=1m, --scan-interval=20s]
"""
    text = deployment().split("      containers:")[0].replace("web", "autoscaler") + flags
    nodes = nodes_of(tmp_path, deployment() + text)
    habit = nodes.habits[0]
    assert (habit.scan, habit.keeps, habit.after_add) == (20, 60, 600)
    up = after(nodes, 8, 200)
    assert max(up) >= 4
    down = after(nodes, 1, 700)  # the clock starts again at 0, when the last nodes were added
    assert down[59] == max(up)
    assert down[60] < max(up)


@pytest.mark.follows("kubernetes_node_pool: nodes, by Karpenter")
def test_karpenter_waits_for_nothing_and_goes_by_its_budget(tmp_path: Path) -> None:
    usual = nodes_of(tmp_path / "a", deployment() + "---" + NODE_POOL, group=False, count=4)
    assert usual.habits[0] == Habits(1, 15, share=0.1, pace=15)
    counts = after(usual, 1, 90, step=15)
    assert counts == [4, 3, 2, 1, 1, 1, 1], "a tenth of them, so one at a time"
    first = usual.paid[0]
    usual.want(WEB, 8)
    usual.settle(100)
    assert (first, usual.paid[0]) == (1, 4), "two pods a node, after one look"
    disruption = """  disruption:
    consolidateAfter: 5m
    consolidationPolicy: WhenEmpty
    budgets: [{nodes: "3"}, {nodes: "0", schedule: "0 9 * * *", duration: 8h}]
"""
    own = nodes_of(
        tmp_path / "b", deployment() + "---" + NODE_POOL + disruption, group=False, count=8
    )
    assert own.habits[0] == Habits(1, 315, share=-3, pace=15, only_empty=True)
    assert after(own, 4, 600, step=15)[-1] == 6, "four pods and two of CoreDNS keep a node each"


def test_pods_that_only_hold_a_place_give_it_up(tmp_path: Path) -> None:
    """The pause pods that https://github.com/kubernetes/autoscaler's FAQ describes."""
    classes = """---
apiVersion: scheduling.k8s.io/v1
kind: PriorityClass
metadata: {name: spare}
value: -10
"""
    given = deployment() + deployment("spare", 3, "priorityClassName: spare") + classes
    nodes = nodes_of(tmp_path / "a", given, count=2)
    nodes.want(WEB, 4)
    assert nodes.room(WEB, 1) == 4, "on the two nodes, where three pods held places"
    nodes.settle(0)
    assert nodes.paid[0] == 4, "their places are made anew: seven pods, two a node"
    plain = nodes_of(tmp_path / "b", given.replace("priorityClassName: spare",
                                                   "restartPolicy: Always"), count=2)  # fmt: skip
    plain.want(WEB, 4)
    assert plain.room(WEB, 1) == 1


def test_a_budget_that_moves_no_pod_is_named(tmp_path: Path) -> None:
    budget = """---
apiVersion: policy/v1
kind: PodDisruptionBudget
metadata: {name: web, namespace: shop}
spec:
  selector: {matchLabels: {app: web}}
  maxUnavailable: 0
"""
    held = nodes_of(tmp_path / "a", deployment() + budget).model.fitter.clusters[0]
    assert ["lets none of its pods be moved" in why for _, _, why in _unlike_here(held)] == [True]
    free = deployment() + budget.replace("maxUnavailable: 0", "maxUnavailable: 1")
    assert not list(_unlike_here(nodes_of(tmp_path / "b", free).model.fitter.clusters[0]))
    kept = deployment(notes="cluster-autoscaler.kubernetes.io/safe-to-evict: 'false'")
    said = list(_unlike_here(nodes_of(tmp_path / "c", kept).model.fitter.clusters[0]))
    assert "its pods may not be moved" in said[0][2]


HPA = """---
apiVersion: autoscaling/v2
kind: HorizontalPodAutoscaler
metadata: {name: web, namespace: shop}
spec:
  scaleTargetRef: {apiVersion: apps/v1, kind: Deployment, name: web}
  minReplicas: 2
  maxReplicas: 20
"""


def test_a_quota_is_the_maximum_that_counts(tmp_path: Path) -> None:
    quota = """---
apiVersion: v1
kind: ResourceQuota
metadata: {name: shop, namespace: shop}
spec: {hard: {requests.cpu: "8", pods: "30"}}
"""
    links = links_of(tmp_path, {"yaml": deployment() + deployment("other", 3) + HPA + quota})
    found = scaling_of(WEB, links)
    assert found is not None
    # Three others ask for 2.4 of the 8 CPUs, and 5.6 are seven pods.
    assert (found.min, found.max) == (2, 7)
    assert "lets 7 pods of it start" in found.unread[0].why
    assert "may ask for 20" in found.unread[0].why


def test_the_pods_of_a_stateful_set_start_one_after_the_other(tmp_path: Path) -> None:
    text = (deployment() + HPA).replace("kind: Deployment", "kind: StatefulSet")
    text = text.replace(", name: web}\n  minR", ", name: web}\n  minR")
    links = links_of(tmp_path / "a", {"yaml": text})
    address = WEB.replace("deployment", "stateful_set")
    rule = scaling_of(address, links)
    assert rule is not None
    assert rule.one_by_one
    scaler = Scaler(rule, 30.0, 2.0)
    scaler._launch(0.0, 3.0)
    assert [(due, n) for due, _, n in scaler._launching] == [(30, 1), (60, 1), (90, 1)]
    together = text.replace(
        "spec:\n  replicas", "spec:\n  podManagementPolicy: Parallel\n  replicas"
    )
    other = scaling_of(address, links_of(tmp_path / "b", {"yaml": together}))
    assert other is not None
    assert not other.one_by_one


def test_a_pod_is_not_ready_before_its_probes_may_ask(tmp_path: Path) -> None:
    probes = """          startupProbe: {httpGet: {path: /, port: 80}, initialDelaySeconds: 40}
          readinessProbe: {httpGet: {path: /, port: 80}, initialDelaySeconds: 20}
"""
    links = links_of(tmp_path / "a", {"yaml": deployment() + probes})
    group = read_group(WEB, links, prices(tmp_path))
    assert group.ready_after == 60
    usual = read_group(WEB, links_of(tmp_path / "b", {"yaml": deployment()}), prices(tmp_path))
    assert usual.ready_after == value_of("pod.ready_s")


def rate_at(address: str) -> str:
    """Return a load that rises to eight times as much for 20 minutes."""
    return f"""
version: 1
drivers: {{rate: {{kind: count, value: 20}}}}
actions:
  read: {{rate: drivers.rate, request: {{at: {address}, steps: [{{do: compute, time: 40ms}}]}}}}
runtime: [{{target: {address}, vcpus: 1}}]
load_profile:
  kind: points
  points: [[0, 1], [600, 1], [660, 8], [1800, 8], [1860, 1], [3600, 1]]
  duration: 3600
  step: 30
  repeats: false
"""


@pytest.mark.follows(
    "kubernetes_deployment: pods, by an autoscaler",
    "azurerm_kubernetes_cluster: nodes of the default pool",
    "google_container_node_pool: nodes",
)
def test_every_cluster_gives_the_same_workload_the_same_pods(tmp_path: Path) -> None:
    """EKS, AKS, GKE and k3s on machines of one's own run the same controller."""
    clusters = {
        "eks": CLUSTER + GROUP.replace("m7i.large", "m7i.2xlarge").replace("= 1\n", "= 3\n"),
        "aks": """
provider "azurerm" {
  features {}
}
resource "azurerm_kubernetes_cluster" "shop" {
  name                = "shop"
  location            = "centralindia"
  resource_group_name = "shop"
  dns_prefix          = "shop"
  default_node_pool {
    name                 = "general"
    vm_size              = "Standard_D8s_v5"
    auto_scaling_enabled = true
    min_count            = 3
    max_count            = 9
  }
}
""",
        "gke": """
provider "google" { region = "asia-south1" }
resource "google_container_cluster" "shop" {
  name     = "shop"
  location = "asia-south1-a"
}
resource "google_container_node_pool" "general" {
  cluster = google_container_cluster.shop.name
  autoscaling {
    min_node_count = 3
    max_node_count = 9
  }
  node_config { machine_type = "e2-standard-8" }
}
""",
        "none": "",
    }
    found, nodes = {}, {}
    for name, code in clusters.items():
        files = {"k8s/app.yaml": deployment() + HPA, **({"main.tf": code} if code else {})}
        played = play(tmp_path / name, files, rate_at(WEB))
        nodes[name] = [p.paid for p in played.pools if p.scales_by == "cluster autoscaler"]
        pool = pool_of(played, "shop/web")
        assert pool.scales_by == "HorizontalPodAutoscaler"
        found[name] = pool.paid
    assert max(found["none"]) >= 8
    assert found["eks"] == found["aks"] == found["gke"] == found["none"]
    assert nodes["none"] == []


@pytest.mark.follows(
    "kubernetes_stateful_set: pods, by an autoscaler",
    "kubernetes_replica_set: pods, by an autoscaler",
    "kubernetes_rollout: pods, by an autoscaler",
)
def test_every_kind_of_workload_scales_as_a_deployment_does(tmp_path: Path) -> None:
    found = {}
    for kind, group in (
        ("Deployment", "apps/v1"),
        ("ReplicaSet", "apps/v1"),
        ("Rollout", "argoproj.io/v1alpha1"),
        ("StatefulSet", "apps/v1"),
    ):
        text = (deployment() + HPA).replace("kind: Deployment", f"kind: {kind}")
        text = text.replace("apps/v1", group)
        name = "".join(f"_{c.lower()}" if c.isupper() else c for c in kind).strip("_")
        address = f"kubernetes.kubernetes_{name}.shop/web"
        pool = pool_of(play(tmp_path / name, {"k8s/app.yaml": text}, rate_at(address)), "shop/web")
        assert pool.scales_by == "HorizontalPodAutoscaler"
        found[kind] = pool.serving
    assert found["Deployment"] == found["ReplicaSet"] == found["Rollout"]
    assert max(found["StatefulSet"]) >= 8
    slower = zip(found["StatefulSet"][20:30], found["Deployment"][20:30], strict=True)
    assert any(a < b for a, b in slower), "each pod waits for the one before it"


@pytest.mark.follows("azurerm_kubernetes_cluster_node_pool: nodes")
def test_nodes_come_for_pods_and_go_when_these_go(tmp_path: Path) -> None:
    code = """
provider "azurerm" {
  features {}
}
resource "azurerm_kubernetes_cluster" "shop" {
  name                = "shop"
  location            = "centralindia"
  resource_group_name = "shop"
  dns_prefix          = "shop"
  default_node_pool {
    name       = "system"
    vm_size    = "Standard_D2s_v5"
    node_count = 1
  }
}
resource "azurerm_kubernetes_cluster_node_pool" "general" {
  name                  = "general"
  kubernetes_cluster_id = azurerm_kubernetes_cluster.shop.id
  vm_size               = "Standard_D2s_v5"
  auto_scaling_enabled  = true
  min_count             = 1
  max_count             = 9
}
"""
    files = {"main.tf": code, "k8s/app.yaml": deployment() + HPA}
    timeline = play(tmp_path, files, rate_at(WEB))
    nodes = next(p.paid for p in timeline.pools if p.scales_by == "cluster autoscaler")
    assert max(nodes) > nodes[0]
    assert nodes[-1] == nodes[0]


def test_what_only_the_cluster_knows_is_named(tmp_path: Path) -> None:
    machines = """---
apiVersion: autoscaling.openshift.io/v1beta1
kind: MachineAutoscaler
metadata: {name: worker, namespace: openshift-machine-api}
spec:
  minReplicas: 2
  maxReplicas: 12
  scaleTargetRef: {apiVersion: machine.openshift.io/v1beta1, kind: MachineSet, name: worker}
"""
    by_nodes = deployment("dns-autoscaler").replace(
        "registry.example.com/dns-autoscaler:1",
        "registry.k8s.io/cpa/cluster-proportional-autoscaler:v1.9.0",
    )
    files = {"k8s/app.yaml": deployment() + HPA + machines + by_nodes}
    gaps = [g for g in play(tmp_path, files, rate_at(WEB)).gaps if "scaling" in g]
    said = "\n".join(g[2] for g in gaps)
    assert "between 2 and 12 machines" in said
    assert "by the number of nodes" in said
