"""One store on EKS, GKE and AKS, each an overlay of the same base, with nodes packed by hand.

Cores one 2 vCPU node leaves, after the cloud's reservation and the pods it runs on each node:

    EKS  m7i.large        2 - 0.07 = 1.93    agent 50m, kube-proxy 100m            1.78
    GKE  e2-standard-2    2 - 0.07 = 1.93    kube-proxy 100m                       1.83
    AKS  Standard_D2s_v5  2 - 0.10 = 1.90    kube-proxy 100m, agents 120m          1.68

The reservations are the clouds' published ones (EKS: the AMI's bootstrap; GKE:
https://cloud.google.com/kubernetes-engine/docs/concepts/plan-node-sizes; AKS:
https://learn.microsoft.com/en-us/azure/aks/node-resource-reservations).

At rest the store asks for 4.0 cores and DNS for 0.2 to 0.5, which is three nodes on each.
With 20 front ends it asks for 8.25 cores. The largest pods go first:

    EKS  1.60 + .1 | 7 x .25 | 7 x .25 | 5 x .25 + 2 x .2 + .1 | the rest    5 nodes
    GKE  1.82      | 7 x .25 | 7 x .25 | 7 x .25               | the rest    5 nodes
    AKS  8.45 cores on 1.68 are 5.03, so                                     6 nodes
"""

from __future__ import annotations

import shutil
from decimal import Decimal
from pathlib import Path

import pytest
from support.kubernetes import STACKS, graph, prices
from support.platform_prices import catalog

from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.engine import EstimateEngine
from stackweight.estimate.model import Estimate
from stackweight.graph.build import StackGraph, build_graph
from stackweight.kubernetes.choice import ClusterChoice
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack

STORE = "kubernetes.kubernetes_{}.store/{}"
FRONTEND = STORE.format("deployment", "frontend")
CLOUDS = [
    ("eks", "aws", "aws_eks_node_group.general", "instance_hours", "0.10605"),
    ("gke", "gcp", "google_container_node_pool.general", "vcpu_hours", "0.04362318"),
    ("aks", "azure", "azurerm_kubernetes_cluster.store", "default_pool_vm_hours", "0.096"),
]


def store(tmp_path: Path, cloud: str, *, cluster: bool = True) -> Path:
    """Copy the base, one overlay and its Terraform, as one team would keep them."""
    source, root = STACKS / "clouds", tmp_path / cloud
    shutil.copytree(source / "base", root / "k8s" / "base")
    shutil.copytree(source / "overlays" / cloud, root / "k8s" / "overlays" / cloud)
    if cluster:
        shutil.copytree(source / "terraform" / cloud, root / "terraform")
    return root


def estimate(
    found: StackGraph, tmp_path: Path, provider: str, frontend_cores: float = 0.0
) -> Estimate:
    usage = {FRONTEND: {"cpu_ms_per_s": frontend_cores * 1000}}
    engine = EstimateEngine(catalog(), prices(tmp_path, provider))
    return engine.estimate(found, usage, PricingAdjustments())


@pytest.mark.parametrize(("cloud", "provider", "pool", "component", "hourly"), CLOUDS)
def test_nodes_at_rest_and_under_load(
    tmp_path: Path, cloud: str, provider: str, pool: str, component: str, hourly: str
) -> None:
    found = graph(store(tmp_path, cloud))
    for cores, pods, nodes in ((0.0, 3, 3), (3.0, 20, 6 if cloud == "aks" else 5)):
        result = estimate(found, tmp_path, provider, cores)
        (cluster,) = result.clusters
        assert [p.nodes for p in cluster.pools] == [nodes]
        assert next(w.pods for w in cluster.workloads if w.address == FRONTEND) == pods
        assert cluster.waiting == []
        cost = {(i.address, i.component_id): i.monthly_usd for i in result.line_items}
        assert cost[pool, component] == pytest.approx(nodes * 730 * Decimal(hourly))


@pytest.mark.parametrize(
    ("cloud", "made"),
    [
        (
            "eks",
            {
                STORE.format("ingress", "store") + "#load_balancer": "aws_lb",
                STORE.format("stateful_set", "cache") + "#data[0]": "aws_ebs_volume",
            },
        ),
        (
            "gke",
            {
                STORE.format("ingress", "store")
                + "#load_balancer": "google_compute_forwarding_rule",
                STORE.format("stateful_set", "cache") + "#data[0]": "google_compute_disk",
            },
        ),
        (
            "aks",
            {
                STORE.format("service", "store") + "#public_ip": "azurerm_public_ip",
                "azurerm_kubernetes_cluster.store#load_balancer": "azurerm_lb",
                STORE.format("stateful_set", "cache") + "#data[0]": "azurerm_managed_disk",
            },
        ),
    ],
)
def test_each_cloud_makes_its_own_front_and_disk(
    tmp_path: Path, cloud: str, made: dict[str, str]
) -> None:
    found = graph(store(tmp_path, cloud))
    types = {a: r.type for a, r in found.resources.items() if "#" in a}
    assert made.items() <= types.items()


def test_autopilot_bills_what_pods_ask_for(tmp_path: Path) -> None:
    choice = ClusterChoice(cloud="gcp", region="us-central1", node_type="autopilot")
    found = estimate(graph(store(tmp_path, "gke", cluster=False), choice), tmp_path, "gcp")
    cost = {(i.address, i.component_id): i.monthly_usd for i in found.line_items}
    pods = f"{FRONTEND}#pods"
    # 3 pods of 250m and 256 MiB at $0.0445 a vCPU-hour and $0.0049225 a GiB-hour.
    assert cost[pods, "vcpu_hours"] == pytest.approx(Decimal("0.75") * 730 * Decimal("0.0445"))
    assert cost[pods, "memory_hours"] == pytest.approx(Decimal("0.75") * 730 * Decimal("0.0049225"))


def test_one_stack_for_three_clouds() -> None:
    """Classes only one cloud has show the cluster; a plain load balancer does not."""

    def cluster_of(found: StackGraph, overlay: str) -> object:
        name = f"kubernetes.overlays/{overlay}:kubernetes_deployment.store/frontend"
        value = found.resources[name].attributes.get("cluster")
        return value.value if value is not None else None

    found = graph(STACKS / "clouds")
    assert cluster_of(found, "eks") == "terraform/eks:aws_eks_cluster.store"
    assert cluster_of(found, "gke") == "terraform/gke:google_container_cluster.store"
    assert cluster_of(found, "aks") is None
    asked = found.resources["kubernetes.overlays/aks:kubernetes_cluster.cluster"]
    assert "the stack has 3 clusters" in (asked.attributes["cluster"].reason or "")
    aks = "terraform/aks:azurerm_kubernetes_cluster.store"
    told = parse_stack(
        STACKS / "clouds",
        ParseOptions(
            clusters={
                "overlays/aks": ClusterChoice(cluster=aks),
                "overlays/eks": ClusterChoice(
                    cloud="gcp", region="us-central1", node_type="e2-standard-4"
                ),
            }
        ),
    )
    found = build_graph(told, catalog())
    assert cluster_of(found, "aks") == aks
    assert str(cluster_of(found, "eks")).endswith("kubernetes_cluster.cluster#control_plane")


def test_objects_for_another_cloud_than_the_cluster_ask(tmp_path: Path) -> None:
    root = store(tmp_path, "gke", cluster=False)
    shutil.copytree(STACKS / "clouds" / "terraform" / "eks", root / "terraform")
    asked = graph(root).resources["kubernetes.kubernetes_cluster.cluster"]
    assert asked.attributes["cloud"].value == "gcp"
    assert asked.attributes["region"].is_unknown
