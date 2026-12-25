"""Kubernetes objects joined to their cluster, and what its cloud creates for them."""

from __future__ import annotations

from pathlib import Path

import pytest
from support.kubernetes import SHOP, graph

from stackweight.graph.build import StackGraph
from stackweight.kubernetes.choice import ClusterChoice
from stackweight.kubernetes.states import COST_STATE
from stackweight.models.graph import EdgeKind

K = "kubernetes.kubernetes_"


@pytest.fixture(scope="module")
def shop() -> StackGraph:
    return graph(SHOP)


def value(found: StackGraph, address: str, name: str) -> object:
    return found.resources[address].attributes[name].value


def test_objects_join_the_only_cluster(shop: StackGraph) -> None:
    web = shop.resources[f"{K}deployment.shop/web"]
    assert web.attributes["cluster"].value == "aws_eks_cluster.shop"
    assert shop.region_of(web.address) == "ap-south-1"
    assert "node" in str(web.attributes[COST_STATE].value)


def test_autoscaler_limits_reach_the_workload(shop: StackGraph) -> None:
    web = f"{K}deployment.shop/web"
    assert (value(shop, web, "min_replicas"), value(shop, web, "max_replicas")) == (3, 20)


def test_what_the_cloud_creates(shop: StackGraph) -> None:
    made = {a: r.type for a, r in shop.resources.items() if "#" in a and a.startswith(K)}
    assert made == {
        f"{K}ingress.shop/web#load_balancer": "aws_lb",
        f"{K}persistent_volume_claim.shop/exports#disk": "aws_ebs_volume",
        f"{K}stateful_set.shop/sessions#data[0]": "aws_ebs_volume",
        f"{K}stateful_set.shop/sessions#data[1]": "aws_ebs_volume",
        f"{K}stateful_set.shop/sessions#data[2]": "aws_ebs_volume",
    }


def test_database_named_in_a_config_map_is_linked(shop: StackGraph) -> None:
    calls = {
        (e.source, e.target) for e in shop.edges if e.kind is EdgeKind.DATA_FLOW and e.attribute
    }
    assert (f"{K}deployment.shop/catalogue", "aws_db_instance.catalogue") in calls
    assert (f"{K}deployment.shop/checkout", "outside.api.stripe.com") in calls


def test_traffic_leaves_through_the_nodes_nat_gateway(shop: StackGraph) -> None:
    assert shop.gateways[f"{K}deployment.shop/web"] == ["aws_nat_gateway.main"]


def test_without_a_cluster_everything_waits_for_an_answer() -> None:
    found = graph(SHOP / "manifests")
    choice = found.resources[f"{K}cluster.cluster"]
    # A StorageClass of the EBS driver shows the cloud; nothing shows the rest.
    assert choice.attributes["cloud"].value == "aws"
    assert choice.attributes["region"].is_unknown
    assert choice.attributes["node_type"].is_unknown
    web = found.resources[f"{K}deployment.shop/web"]
    assert web.attributes[COST_STATE].is_unknown
    assert f"{K}cluster.cluster" in (web.attributes[COST_STATE].reason or "")


@pytest.mark.parametrize(
    ("cloud", "region", "machine", "types"),
    [
        ("aws", "ap-south-1", "m7i.large", {"aws_eks_cluster", "aws_eks_node_group"}),
        ("azure", "eastus", "Standard_D4s_v5", {"azurerm_kubernetes_cluster", "azurerm_lb"}),
        (
            "gcp",
            "us-central1",
            "e2-standard-4",
            {"google_container_cluster", "google_container_node_pool"},
        ),
    ],
)
def test_a_choice_makes_the_cluster(cloud: str, region: str, machine: str, types: set[str]) -> None:
    choice = ClusterChoice.model_validate(
        {"cloud": cloud, "region": region, "node_type": machine, "max_nodes": 9}
    )
    found = graph(SHOP / "manifests", choice)
    made = {r.type for r in found.resources.values() if r.derived_from}
    assert types <= made
    web = found.resources[f"{K}deployment.shop/web"]
    assert str(web.attributes["cluster"].value).startswith(f"{K}cluster.cluster#")


def test_fargate_bills_pods() -> None:
    choice = ClusterChoice(cloud="aws", region="ap-south-1", node_type="fargate")
    found = graph(SHOP / "manifests", choice)
    pods = found.resources[f"{K}deployment.shop/web#pods"]
    assert pods.type == "aws_eks_fargate_pod"
    assert (pods.attributes["vcpu"].value, pods.attributes["memory_gb"].value) == (0.25, 0.5)
    agent = found.resources[f"{K}daemonset.logging/log-agent"]
    assert "Fargate runs no DaemonSets" in str(agent.attributes[COST_STATE].value)


def test_several_clusters_need_an_answer(tmp_path: Path) -> None:
    (tmp_path / "main.tf").write_text(
        'provider "aws" { region = "eu-west-1" }\n'
        'resource "aws_eks_cluster" "a" { name = "a" }\n'
        'resource "aws_eks_cluster" "b" { name = "b" }\n'
        'resource "aws_eks_node_group" "b" {\n  cluster_name = aws_eks_cluster.b.name\n'
        '  instance_types = ["m7i.large"]\n  scaling_config {\n    desired_size = 2\n'
        "    min_size = 2\n    max_size = 4\n  }\n}\n"
    )
    (tmp_path / "web.yaml").write_text(
        "apiVersion: apps/v1\nkind: Deployment\nmetadata: {name: web}\n"
        "spec: {template: {spec: {containers: [{name: a}]}}}\n"
    )
    asked = graph(tmp_path).resources["kubernetes.kubernetes_cluster.cluster"]
    assert "aws_eks_cluster.a, aws_eks_cluster.b" in (asked.attributes["cluster"].reason or "")
    told = graph(tmp_path, ClusterChoice(cluster="aws_eks_cluster.b"))
    web = told.resources["kubernetes.kubernetes_deployment.default/web"]
    assert web.attributes["cluster"].value == "aws_eks_cluster.b"


TERRAFORM = """
provider "aws" { region = "eu-west-1" }
resource "aws_eks_cluster" "shop" { name = "shop" }
resource "kubernetes_deployment_v1" "web" {
  metadata {
    name      = "web"
    namespace = "shop"
    labels    = { app = "web" }
  }
  spec {
    replicas = 2
    selector { match_labels = { app = "web" } }
    template {
      metadata { labels = { app = "web" } }
      spec {
        container {
          name  = "web"
          image = "nginx:1.27"
          env {
            name  = "API"
            value = "http://api:80"
          }
          resources {
            requests = { cpu = "250m", memory = "256Mi" }
            limits   = { memory = "512Mi" }
          }
        }
      }
    }
  }
}
resource "kubernetes_service" "web" {
  metadata {
    name      = "web"
    namespace = "shop"
  }
  spec {
    type     = "LoadBalancer"
    selector = { app = "web" }
    port { port = 80 }
  }
}
resource "kubernetes_manifest" "scaler" {
  manifest = {
    apiVersion = "autoscaling/v2"
    kind       = "HorizontalPodAutoscaler"
    metadata   = { name = "web", namespace = "shop" }
    spec = {
      minReplicas    = 2
      maxReplicas    = 8
      scaleTargetRef = { kind = "Deployment", name = "web" }
    }
  }
}
"""


def test_terraforms_kubernetes_provider_reads_the_same(tmp_path: Path) -> None:
    (tmp_path / "main.tf").write_text(TERRAFORM)
    found = graph(tmp_path)
    web = found.resources["kubernetes_deployment_v1.web"]
    assert web.attributes["pod_cpu_request"].value == 0.25
    assert web.attributes["pod_memory_limit_gib"].value == 0.5
    assert web.attributes["max_replicas"].value == 8
    assert web.attributes["cluster"].value == "aws_eks_cluster.shop"
    pairs = {(e.source, e.target) for e in found.edges}
    assert ("kubernetes_service.web", "kubernetes_deployment_v1.web") in pairs
    assert found.resources["kubernetes_service.web#load_balancer"].type == "aws_elb"
