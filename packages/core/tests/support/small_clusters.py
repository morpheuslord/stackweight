"""One small web service on a cluster of two nodes, for each cloud and each way to write it."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from decimal import Decimal
from typing import Any, Final

from support.azure import arm
from support.small_systems import HOURS

__all__ = ["AT_REST", "CLUSTERS", "DEFAULT_POOL", "OBJECTS", "WEB", "load_text"]

type Files = Mapping[str, str | dict[str, Any]]

WEB: Final = "kubernetes.kubernetes_deployment.shop/web"

AT_REST: Final = {
    # The control plane, two m7i.large and the 20 GB of gp3 each node group node gets.
    "eks": 73 + 2 * HOURS * Decimal("0.10605") + 2 * 20 * Decimal("0.0912"),
    # Two Standard_D2s_v5 with a P10 disk, the address and the balancer AKS makes to go out.
    "aks": 2 * HOURS * Decimal("0.096")
    + 2 * Decimal("19.71")
    + HOURS * Decimal("0.005")
    + HOURS * Decimal("0.025"),
    # The first zonal cluster's fee is free; two e2-standard-2 with 50 GB of balanced disk.
    "gke": 2 * HOURS * (2 * Decimal("0.02181159") + 8 * Decimal("0.00292353"))
    + 2 * 50 * Decimal("0.1"),
    # Two m6i.large with the 8 GB disk an image brings.
    "self-managed": 2 * HOURS * Decimal("0.101") + 2 * 8 * Decimal("0.0912"),
}

DEFAULT_POOL: Final = HOURS * (Decimal("0.02181159") + 4 * Decimal("0.00292353")) + 100 * Decimal(
    "0.1"
)
"""The one e2-medium node GKE makes with a cluster, which Ansible's module cannot leave out."""

_EKS = """
provider "aws" { region = "ap-south-1" }
resource "aws_eks_cluster" "shop" {
  name    = "shop"
  version = "1.35"
}
resource "aws_eks_node_group" "general" {
  cluster_name   = aws_eks_cluster.shop.name
  instance_types = ["m7i.large"]
  scaling_config {
    min_size     = 2
    desired_size = 2
    max_size     = 2
  }
}
"""
_AKS = """
provider "azurerm" {
  features {}
}
resource "azurerm_kubernetes_cluster" "shop" {
  name                = "shop"
  location            = "eastus"
  resource_group_name = "shop"
  dns_prefix          = "shop"
  kubernetes_version  = "1.34"
  default_node_pool {
    name       = "system"
    vm_size    = "Standard_D2s_v5"
    node_count = 2
  }
}
"""
_GKE = """
provider "google" {
  project = "shop"
  region  = "us-central1"
}
resource "google_container_cluster" "shop" {
  name                     = "shop"
  location                 = "us-central1-a"
  remove_default_node_pool = true
  initial_node_count       = 1
}
resource "google_container_node_pool" "general" {
  name       = "general"
  cluster    = google_container_cluster.shop.name
  location   = "us-central1-a"
  node_count = 2
  node_config {
    machine_type = "e2-standard-2"
    disk_size_gb = 50
    disk_type    = "pd-balanced"
  }
}
"""
_K3S = """
provider "aws" { region = "ap-south-1" }
resource "aws_instance" "server" {
  ami           = "ami-0abc"
  instance_type = "m6i.large"
  user_data     = "curl -sfL https://get.k3s.io | sh -s - server"
}
resource "aws_instance" "agent" {
  ami           = "ami-0abc"
  instance_type = "m6i.large"
  user_data     = "curl -sfL https://get.k3s.io | K3S_URL=https://server:6443 K3S_TOKEN=x sh -"
}
"""

_EKS_TEMPLATE: dict[str, Any] = {
    "AWSTemplateFormatVersion": "2010-09-09",
    "Resources": {
        "Shop": {
            "Type": "AWS::EKS::Cluster",
            "Properties": {
                "Name": "shop",
                "Version": "1.35",
                "RoleArn": "arn:aws:iam::123456789012:role/eks",
                "ResourcesVpcConfig": {"SubnetIds": ["subnet-1", "subnet-2"]},
            },
        },
        "General": {
            "Type": "AWS::EKS::Nodegroup",
            "Properties": {
                "ClusterName": {"Ref": "Shop"},
                "NodeRole": "arn:aws:iam::123456789012:role/node",
                "Subnets": ["subnet-1", "subnet-2"],
                "InstanceTypes": ["m7i.large"],
                "ScalingConfig": {"MinSize": 2, "DesiredSize": 2, "MaxSize": 2},
            },
        },
    },
}

_AKS_BICEP = """
resource shop 'Microsoft.ContainerService/managedClusters@2024-09-01' = {
  name: 'shop'
  location: 'eastus'
  identity: { type: 'SystemAssigned' }
  properties: {
    kubernetesVersion: '1.34'
    dnsPrefix: 'shop'
    agentPoolProfiles: [
      { name: 'system', mode: 'System', vmSize: 'Standard_D2s_v5', count: 2 }
    ]
  }
}
"""
_AKS_ARM = arm(
    [
        {
            "type": "Microsoft.ContainerService/managedClusters",
            "apiVersion": "2024-09-01",
            "name": "shop",
            "location": "eastus",
            "identity": {"type": "SystemAssigned"},
            "properties": {
                "kubernetesVersion": "1.34",
                "dnsPrefix": "shop",
                "agentPoolProfiles": [
                    {"name": "system", "mode": "System", "vmSize": "Standard_D2s_v5", "count": 2}
                ],
            },
        }
    ]
)
_EKS_PLAYBOOK = """
- hosts: localhost
  gather_facts: false
  module_defaults:
    group/aws: {region: ap-south-1}
  tasks:
    - name: Shop
      community.aws.eks_cluster:
        name: shop
        version: "1.35"
        role_arn: arn:aws:iam::123456789012:role/eks
        subnets: [subnet-1, subnet-2]
        security_groups: [sg-1]
    - name: General
      community.aws.eks_nodegroup:
        name: general
        cluster_name: shop
        node_role: arn:aws:iam::123456789012:role/node
        subnets: [subnet-1, subnet-2]
        instance_types: [m7i.large]
        scaling_config: {min_size: 2, desired_size: 2, max_size: 2}
"""
_GKE_PLAYBOOK = """
- hosts: localhost
  gather_facts: false
  tasks:
    - name: Shop
      google.cloud.gcp_container_cluster:
        {name: shop, project: shop, location: us-central1-a, initial_node_count: 1}
      register: cluster
    - name: General
      google.cloud.gcp_container_node_pool:
        name: general
        project: shop
        cluster: "{{ cluster }}"
        location: us-central1-a
        initial_node_count: 2
        config: {machine_type: e2-standard-2, disk_size_gb: 50, disk_type: pd-balanced}
"""

CLUSTERS: Final[Mapping[str, Files]] = {
    "eks": {"infra/main.tf": _EKS},
    "aks": {"infra/main.tf": _AKS},
    "gke": {"infra/main.tf": _GKE},
    "self-managed": {"infra/main.tf": _K3S},
    "eks-cloudformation": {"infra/cluster.json": _EKS_TEMPLATE},
    "eks-cdk": {
        "infra/cdk.json": {"app": "node app.js"},
        "infra/cdk.out/manifest.json": {
            "version": "48.0.0",
            "artifacts": {
                "Shop": {
                    "type": "aws:cloudformation:stack",
                    "environment": "aws://123456789012/ap-south-1",
                    "properties": {"templateFile": "Shop.template.json"},
                }
            },
        },
        "infra/cdk.out/Shop.template.json": _EKS_TEMPLATE,
    },
    "eks-ansible": {"infra/site.yml": _EKS_PLAYBOOK},
    "aks-bicep": {"infra/main.bicep": _AKS_BICEP},
    "aks-arm": {"infra/azuredeploy.json": _AKS_ARM},
    "gke-ansible": {"infra/site.yml": _GKE_PLAYBOOK},
}

_DEPLOYMENT = """
apiVersion: apps/v1
kind: Deployment
metadata: {name: web, namespace: shop}
spec:
  replicas: %s
  selector: {matchLabels: {app: web}}
  template:
    metadata: {labels: {app: web}}
    spec:
      containers:
        - name: web
          image: registry.example.com/web:1
          resources: {requests: {cpu: 500m, memory: 256Mi}, limits: {cpu: "%s", memory: 512Mi}}
"""
_SERVICE = """
apiVersion: v1
kind: Service
metadata: {name: web, namespace: shop}
spec: {selector: {app: web}, ports: [{port: 80}]}
"""


def _manifests() -> Files:
    return {"k8s/web.yaml": _DEPLOYMENT % (2, 1), "k8s/service.yaml": _SERVICE}


def _kustomize() -> Files:
    """One pod with half a core in the base; the overlay makes it two pods with a whole one."""
    return {
        "k8s/base/web.yaml": _DEPLOYMENT % (1, "500m"),
        "k8s/base/service.yaml": _SERVICE,
        "k8s/base/kustomization.yaml": "resources: [web.yaml, service.yaml]\n",
        "k8s/live/kustomization.yaml": """
        resources: [../base]
        replicas: [{name: web, count: 2}]
        patches:
          - target: {kind: Deployment, name: web}
            patch: |-
              - op: replace
                path: /spec/template/spec/containers/0/resources/limits/cpu
                value: "1"
        """,
    }


def _helm() -> Files:
    return {
        "k8s/Chart.yaml": "apiVersion: v2\nname: web\nversion: 1.0.0\n",
        "k8s/values.yaml": "replicas: 2\ncpu: 1\n",
        "k8s/templates/web.yaml": _DEPLOYMENT % ("{{ .Values.replicas }}", "{{ .Values.cpu }}"),
        "k8s/templates/service.yaml": _SERVICE,
    }


OBJECTS: Final[Mapping[str, Callable[[], Files]]] = {
    "manifests": _manifests,
    "kustomize": _kustomize,
    "helm": _helm,
}


def load_text(rate: float, ms: float = 10) -> str:
    """Say that a request is ``ms`` of work in a web pod."""
    return f"""
version: 1
drivers:
  rate: {{kind: rate, value: {rate}, every: second}}
  peak_factor: {{kind: count, value: 1}}
actions:
  view:
    rate: drivers.rate
    request:
      at: "{WEB}"
      reply: 1B
      steps: [{{do: compute, time: {ms}ms}}]
"""
