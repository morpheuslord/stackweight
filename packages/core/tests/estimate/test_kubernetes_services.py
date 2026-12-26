"""One store on EKS, AKS, GKE and on machines people run themselves.

The store asks for 4.0 cores. ``test_kubernetes_clouds.py`` works out the three nodes it needs on
each managed service. On a self-managed cluster the kubelet reserves nothing by default, and the
network agent asks for 100m on each node (Flannel), so a 2 vCPU node leaves 1.90 cores:

    4.0 + 0.2 for DNS = 4.2 cores on 1.90 are 2.2, so three nodes

and its control plane is one more machine to pay for.
"""

from __future__ import annotations

import shutil
from decimal import Decimal
from pathlib import Path

import pytest
from pydantic import ValidationError
from support.kubernetes import STACKS, graph, prices
from support.platform_prices import catalog

from stackweight.cli.cluster_table import cluster_lines
from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.engine import EstimateEngine
from stackweight.estimate.model import Estimate
from stackweight.graph.build import StackGraph
from stackweight.kubernetes.choice import ClusterChoice
from stackweight.kubernetes.services import SERVICE_NAMES, service_label

HOURS = 730
CHOICE = "kubernetes.kubernetes_cluster.cluster"
FRONTEND = "kubernetes.kubernetes_deployment.store/frontend"
CACHE = "kubernetes.kubernetes_stateful_set.store/cache"
SERVICE = "kubernetes.kubernetes_service.store/store"
M7I, D2S, E2 = Decimal("0.10605"), Decimal("0.096"), Decimal("0.04362318") + Decimal("0.02338952")


def manifests(tmp_path: Path, extra: str = "") -> Path:
    """Copy the store's manifests, which name no cloud."""
    root = tmp_path / "store"
    shutil.copytree(STACKS / "clouds" / "base", root / "k8s")
    if extra:
        (root / "k8s" / "extra.yaml").write_text(extra)
        file = root / "k8s" / "kustomization.yaml"
        file.write_text(file.read_text().replace("resources: [", "resources: [extra.yaml, "))
    return root


def estimate(found: StackGraph, tmp_path: Path, *providers: str) -> Estimate:
    engine = EstimateEngine(catalog(), prices(tmp_path, *providers))
    return engine.estimate(found, {}, PricingAdjustments())


def costs(found: Estimate) -> dict[tuple[str, str], Decimal | None]:
    return {(i.address, i.component_id): i.monthly_usd for i in found.line_items}


MANAGED = [
    ("eks", "aws", "ap-south-1", "m7i.large", {("control_plane", "cluster_hours"): 73}),
    ("aks", "azure", "eastus", "Standard_D2s_v5", {}),
    ("gke", "gcp", "us-central1", "e2-standard-2", {("control_plane", "management_fee"): 73}),
]


@pytest.mark.parametrize(("service", "provider", "region", "machine", "fees"), MANAGED)
def test_a_managed_service_is_named_and_charges_its_own_fees(
    tmp_path: Path,
    service: str,
    provider: str,
    region: str,
    machine: str,
    fees: dict[tuple[str, str], int],
) -> None:
    choice = ClusterChoice.model_validate(
        {"service": service, "region": region, "node_type": machine}
    )
    found = graph(manifests(tmp_path), choice)
    result = estimate(found, tmp_path, provider)
    (cluster,) = result.clusters
    assert (cluster.service, cluster.cloud) == (service, provider)
    assert SERVICE_NAMES[service] in cluster_lines(cluster)[0]
    assert [p.nodes for p in cluster.pools] == [3]
    assert found.resources[FRONTEND].attributes["cluster_service"].value == service
    cost = costs(result)
    paid = {k: v for k, v in cost.items() if k[1] in ("cluster_hours", "management_fee")}
    assert paid == {(f"{CHOICE}#{a}", c): Decimal(v) for (a, c), v in fees.items()}


def test_the_nodes_of_a_chosen_gke_cluster_are_all_paid_for(tmp_path: Path) -> None:
    """The count the pods need is priced, not the smallest size of the autoscaler."""
    choice = ClusterChoice(service="gke", region="us-central1", node_type="e2-standard-2")
    cost = costs(estimate(graph(manifests(tmp_path), choice), tmp_path, "gcp"))
    assert cost[f"{CHOICE}#nodes", "vcpu_hours"] == 3 * HOURS * Decimal("0.04362318")


OWN = [
    ("aws", "ap-south-1", "m7i.large", "instance_hours", M7I),
    ("azure", "eastus", "Standard_D2s_v5", "vm_hours", D2S),
    ("gcp", "us-central1", "e2-standard-2", "vcpu_hours", Decimal("0.04362318")),
]


@pytest.mark.parametrize(("cloud", "region", "machine", "component", "hourly"), OWN)
def test_a_self_managed_cluster_pays_for_its_control_plane_as_a_machine(
    tmp_path: Path, cloud: str, region: str, machine: str, component: str, hourly: Decimal
) -> None:
    said = {"service": "self-managed", "cloud": cloud, "region": region, "node_type": machine}
    result = estimate(
        graph(manifests(tmp_path), ClusterChoice.model_validate(said)), tmp_path, cloud
    )
    (cluster,) = result.clusters
    assert (cluster.service, cluster.cloud) == ("self-managed", cloud)
    assert [p.nodes for p in cluster.pools] == [1, 3]
    cost = costs(result)
    assert cost[f"{CHOICE}#control_plane", component] == HOURS * hourly
    assert cost[f"{CHOICE}#nodes", component] == 3 * HOURS * hourly
    assert not {c for _, c in cost} & {"cluster_hours", "management_fee"}


def test_three_control_planes_and_a_fixed_number_of_nodes(tmp_path: Path) -> None:
    choice = ClusterChoice(
        service="self-managed",
        cloud="aws",
        region="ap-south-1",
        node_type="m7i.large",
        nodes=5,
        control_planes=3,
    )
    (cluster,) = estimate(graph(manifests(tmp_path), choice), tmp_path).clusters
    assert [p.nodes for p in cluster.pools] == [3, 5]
    # Only its own system pods run on a control plane, by its taint.
    assert all("control_plane" not in " ".join(w.runs_on) for w in cluster.workloads)


OWN_MACHINES = {"cloud": "own", "node_cpu": 4, "node_memory_gib": 16}


def test_hardware_of_ones_own_costs_what_the_person_says(tmp_path: Path) -> None:
    choice = ClusterChoice.model_validate({**OWN_MACHINES, "node_monthly_usd": 30})
    result = estimate(graph(manifests(tmp_path), choice), tmp_path)
    (cluster,) = result.clusters
    assert (cluster.service, cluster.cloud) == ("self-managed", "own")
    # 4.2 cores on machines of 4, less 0.1 for the network agent, are two and one to lead.
    assert [p.nodes for p in cluster.pools] == [1, 2]
    assert result.totals.total_usd == 3 * 30
    assert "as many machines as the busiest hour needs" in (cluster.pools[1].reason or "")


def test_hardware_without_a_price_is_not_free(tmp_path: Path) -> None:
    result = estimate(
        graph(manifests(tmp_path), ClusterChoice.model_validate(OWN_MACHINES)), tmp_path
    )
    assert result.resource_states[f"{CHOICE}#nodes"] == "unpriced"
    assert "costs a month" in result.resource_reasons[f"{CHOICE}#nodes"]


def test_hardware_without_a_size_asks_for_it(tmp_path: Path) -> None:
    found = graph(manifests(tmp_path), ClusterChoice(cloud="own"))
    asked = found.resources[CHOICE].attributes
    assert {n for n, v in asked.items() if v.is_unknown and n != "cost_state"} == {
        "node_cpu",
        "node_memory_gib",
        "node_monthly_usd",
    }
    assert estimate(found, tmp_path).resource_states[FRONTEND] == "unpriced"


@pytest.mark.parametrize(
    ("said", "message"),
    [
        ({"service": "gke", "cloud": "aws"}, "gke runs on gcp, not on aws"),
        ({"service": "openshift"}, "'eks', 'aks', 'gke' or 'self-managed'"),
        ({"cloud": "own", "node_cpu": 0}, "greater than or equal to 1"),
    ],
)
def test_a_choice_that_cannot_be_is_refused(said: dict[str, object], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        ClusterChoice.model_validate(said)


def test_a_service_does_not_have_the_pods_of_another(tmp_path: Path) -> None:
    choice = ClusterChoice(service="aks", region="eastus", node_type="fargate")
    result = estimate(graph(manifests(tmp_path), choice), tmp_path, "azure")
    assert "Azure AKS has no fargate" in result.resource_reasons[CHOICE]


def test_labels() -> None:
    assert service_label("eks", "aws") == "Amazon EKS"
    assert service_label("self-managed", "gcp") == "self-managed, on Google Cloud"
    assert service_label("self-managed", "own") == "self-managed, own hardware"


# Machines of the stack that install Kubernetes

KUBEADM = """
provider "aws" { region = "ap-south-1" }
resource "aws_instance" "control" {
  ami           = "ami-1"
  instance_type = "m7i.large"
  user_data     = "#!/bin/bash\\nkubeadm init --pod-network-cidr=10.244.0.0/16"
}
resource "aws_launch_template" "worker" {
  image_id      = "ami-1"
  instance_type = "m7i.large"
  user_data     = base64encode("#!/bin/bash\\nkubeadm join 10.0.0.4:6443 --token a.b")
}
resource "aws_autoscaling_group" "workers" {
  min_size         = 2
  desired_capacity = 3
  max_size         = 6
  launch_template { id = aws_launch_template.worker.id }
}
"""
K3S = """
provider "google" { region = "us-central1" }
resource "google_compute_instance" "server" {
  name                    = "server"
  machine_type            = "e2-standard-2"
  zone                    = "us-central1-a"
  metadata_startup_script = "curl -sfL https://get.k3s.io | sh -s - server"
}
resource "google_compute_instance" "agent" {
  count                   = 2
  name                    = "agent-${count.index}"
  machine_type            = "e2-standard-2"
  zone                    = "us-central1-a"
  metadata_startup_script = "curl -sfL https://get.k3s.io | K3S_URL=https://server:6443 sh -"
}
"""


def machines(tmp_path: Path, code: str, extra: str = "") -> StackGraph:
    root = manifests(tmp_path, extra)
    (root / "terraform").mkdir()
    (root / "terraform" / "main.tf").write_text(code)
    return graph(root)


def test_machines_that_run_kubeadm_are_the_cluster(tmp_path: Path) -> None:
    result = estimate(machines(tmp_path, KUBEADM), tmp_path)
    (cluster,) = result.clusters
    assert (cluster.address, cluster.service, cluster.cloud) == (
        "aws_instance.control",
        "self-managed",
        "aws",
    )
    assert {p.address: p.nodes for p in cluster.pools} == {
        "aws_autoscaling_group.workers": 3,
        "aws_instance.control": 1,
    }
    front = next(w for w in cluster.workloads if w.address == FRONTEND)
    assert front.runs_on == ["aws_autoscaling_group.workers"]
    assert costs(result)["aws_autoscaling_group.workers", "instance_hours"] == 3 * HOURS * M7I


def test_k3s_runs_pods_on_its_server_and_brings_its_own_front_and_disks(tmp_path: Path) -> None:
    service = """apiVersion: v1
kind: Service
metadata: {name: public, namespace: store}
spec: {type: LoadBalancer, selector: {app: frontend}, ports: [{port: 80}]}
"""
    found = machines(tmp_path, K3S, service)
    result = estimate(found, tmp_path, "gcp")
    (cluster,) = result.clusters
    assert cluster.address == "google_compute_instance.server"
    assert "google_compute_instance.server" in {p for w in cluster.workloads for p in w.runs_on}
    public = "kubernetes.kubernetes_service.store/public"
    assert result.resource_states[public] == "free"
    assert "the service balancer of k3s" in result.resource_reasons[public]
    assert not [a for a in found.resources if a.startswith((f"{public}#", f"{CACHE}#"))]


def test_a_script_that_only_talks_about_kubernetes_makes_no_cluster(tmp_path: Path) -> None:
    code = KUBEADM.replace("kubeadm init --pod-network-cidr=10.244.0.0/16", "echo no cluster here")
    code = code.replace("kubeadm join 10.0.0.4:6443 --token a.b", "kubectl get nodes")
    found = machines(tmp_path, code)
    assert found.resources[CHOICE].attributes["cloud"].is_unknown


# What a self-managed cluster does not bring

PUBLIC = """apiVersion: v1
kind: Service
metadata: {name: public, namespace: store}
spec: {type: LoadBalancer, selector: {app: frontend}, ports: [{port: 80}]}
"""
METALLB = """---
apiVersion: metallb.io/v1beta1
kind: IPAddressPool
metadata: {name: office, namespace: metallb-system}
spec: {addresses: [192.168.1.240-192.168.1.250]}
"""
CONTROLLER = """---
apiVersion: apps/v1
kind: Deployment
metadata: {name: ccm, namespace: kube-system}
spec:
  replicas: 1
  selector: {matchLabels: {app: ccm}}
  template:
    metadata: {labels: {app: ccm}}
    spec:
      containers:
        - name: ccm
          image: registry.k8s.io/provider-aws/cloud-controller-manager:v1.31.0
          resources: {requests: {cpu: 10m, memory: 20Mi}}
"""
ON_AWS = ClusterChoice(
    service="self-managed", cloud="aws", region="ap-south-1", node_type="m7i.large"
)


@pytest.mark.parametrize(
    ("extra", "state", "why"),
    [
        ("", "unpriced", "a self-managed cluster has no load balancer of its own"),
        (METALLB, "free", "answered by the cluster's own nodes"),
        (CONTROLLER, "free", "priced as kubernetes.kubernetes_service.store/public#load_balancer"),
    ],
)
def test_who_answers_a_load_balancer_service(
    tmp_path: Path, extra: str, state: str, why: str
) -> None:
    result = estimate(graph(manifests(tmp_path, PUBLIC + extra), ON_AWS), tmp_path)
    address = "kubernetes.kubernetes_service.store/public"
    assert result.resource_states[address] == state
    assert why in result.resource_reasons[address]
    paid = (f"{address}#load_balancer", "hours") in costs(result)
    assert paid == (extra == CONTROLLER)


def test_a_disk_is_made_in_whole_gib(tmp_path: Path) -> None:
    """25 GB are 23.3 GiB, and the EBS driver asks AWS for a volume of 24."""
    claim = """---
apiVersion: v1
kind: PersistentVolumeClaim
metadata: {name: files, namespace: store}
spec: {storageClassName: gp3, resources: {requests: {storage: 25G}}}
"""
    choice = ClusterChoice(service="eks", region="ap-south-1", node_type="m7i.large")
    result = estimate(graph(manifests(tmp_path, claim), choice), tmp_path)
    address = "kubernetes.kubernetes_persistent_volume_claim.store/files#disk"
    (disk,) = [i for i in result.line_items if i.address == address]
    assert disk.quantity == 24


def test_a_disk_needs_a_storage_class_of_the_stack(tmp_path: Path) -> None:
    result = estimate(graph(manifests(tmp_path), ON_AWS), tmp_path)
    assert result.resource_states[CACHE] == "unpriced"
    assert "a self-managed cluster brings no disks" in result.resource_reasons[CACHE]
    class_ = """apiVersion: storage.k8s.io/v1
kind: StorageClass
metadata:
  name: fast
  annotations: {storageclass.kubernetes.io/is-default-class: "true"}
provisioner: ebs.csi.aws.com
parameters: {type: gp3}
"""
    second = tmp_path / "second"
    found = graph(manifests(second, class_), ON_AWS)
    assert found.resources[f"{CACHE}#data[0]"].type == "aws_ebs_volume"


# Clues

CLUES = [
    ("node_selector", "eks.amazonaws.com/nodegroup: general", "aws", "eks"),
    ("node_selector", "kubernetes.azure.com/agentpool: general", "azure", "aks"),
    ("node_selector", "cloud.google.com/gke-nodepool: general", "gcp", "gke"),
]


@pytest.mark.parametrize(("_", "label", "cloud", "service"), CLUES)
def test_a_label_of_a_services_nodes_gives_it_away(
    tmp_path: Path, _: str, label: str, cloud: str, service: str
) -> None:
    pod = f"""apiVersion: apps/v1
kind: Deployment
metadata: {{name: report, namespace: store}}
spec:
  replicas: 1
  selector: {{matchLabels: {{app: report}}}}
  template:
    metadata: {{labels: {{app: report}}}}
    spec:
      nodeSelector: {{{label}}}
      containers: [{{name: report, image: report, resources: {{requests: {{cpu: 100m}}}}}}]
"""
    asked = graph(manifests(tmp_path, pod)).resources[CHOICE].attributes
    assert (asked["cloud"].value, asked["service"].value) == (cloud, service)
    for name in ("cloud", "service"):
        assert asked[name].source == "assumed"
        assert label.partition(":")[0] in (asked[name].reason or "")
    assert asked["region"].is_unknown and asked["node_type"].is_unknown


def test_metallb_shows_a_self_managed_cluster_but_not_where(tmp_path: Path) -> None:
    asked = graph(manifests(tmp_path, METALLB)).resources[CHOICE].attributes
    assert asked["service"].value == "self-managed"
    assert asked["cloud"].is_unknown


def test_a_kubeadm_file_is_a_clue_too(tmp_path: Path) -> None:
    root = manifests(tmp_path)
    (root / "kubeadm.yaml").write_text(
        "apiVersion: kubeadm.k8s.io/v1beta4\nkind: ClusterConfiguration\n"
        "kubernetesVersion: v1.34.0\n"
    )
    found = graph(root)
    values = {r.attributes["service"].value for r in found.resources.values() if r.type == CLUSTER}
    assert "self-managed" in values


CLUSTER = "kubernetes_cluster"


# Parts of the managed services

AKS_VIRTUAL = """
resource "azurerm_kubernetes_cluster" "store" {
  name                = "store"
  location            = "eastus"
  resource_group_name = "store"
  aci_connector_linux { subnet_name = "pods" }
  default_node_pool {
    name       = "system"
    vm_size    = "Standard_D2s_v5"
    node_count = 3
  }
}
"""
BURST = """apiVersion: apps/v1
kind: Deployment
metadata: {name: burst, namespace: store}
spec:
  replicas: 4
  selector: {matchLabels: {app: burst}}
  template:
    metadata: {labels: {app: burst}}
    spec:
      nodeSelector: {type: virtual-kubelet}
      tolerations: [{key: virtual-kubelet.io/provider, operator: Exists}]
      containers:
        - {name: burst, image: burst, resources: {requests: {cpu: "1", memory: 2Gi}}}
"""


def test_pods_on_aks_virtual_nodes_are_container_instances(tmp_path: Path) -> None:
    found = machines(tmp_path, AKS_VIRTUAL, BURST)
    burst = "kubernetes.kubernetes_deployment.store/burst"
    made = found.resources[f"{burst}#pods"]
    assert made.type == "azurerm_kubernetes_virtual_pod"
    assert {n: made.attributes[n].value for n in ("vcpu", "memory_gb", "pods")} == {
        "vcpu": 1.0,
        "memory_gb": 2.0,
        "pods": 4,
    }
    assert f"{FRONTEND}#pods" not in found.resources
    (cluster,) = estimate(found, tmp_path, "azure").clusters
    assert [p.nodes for p in cluster.pools] == [3], "its pods take no room on the nodes"


def test_a_declared_cluster_without_nodes_can_be_given_some(tmp_path: Path) -> None:
    root = manifests(tmp_path)
    (root / "main.tf").write_text(
        'provider "aws" { region = "ap-south-1" }\n'
        'resource "aws_eks_cluster" "store" { name = "store" }\n'
    )
    result = estimate(graph(root, ClusterChoice(node_type="m7i.large")), tmp_path)
    (cluster,) = result.clusters
    assert cluster.address == "aws_eks_cluster.store"
    assert [p.nodes for p in cluster.pools] == [3]
    fees = [i for i in result.line_items if i.component_id == "cluster_hours"]
    assert len(fees) == 1, "the control plane is not paid for twice"


def test_a_declared_gke_pool_with_a_total_minimum_pays_for_the_nodes_its_pods_need(
    tmp_path: Path,
) -> None:
    code = """
resource "google_container_cluster" "store" {
  name                     = "store"
  location                 = "us-central1"
  remove_default_node_pool = true
}
resource "google_container_node_pool" "general" {
  cluster  = google_container_cluster.store.name
  location = "us-central1"
  autoscaling {
    total_min_node_count = 1
    total_max_node_count = 9
  }
  node_config { machine_type = "e2-standard-2" }
}
"""
    result = estimate(machines(tmp_path, code), tmp_path, "gcp")
    paid = costs(result)["google_container_node_pool.general", "vcpu_hours"]
    assert [p.nodes for p in result.clusters[0].pools] == [3]
    assert paid == 3 * HOURS * Decimal("0.04362318")


def test_the_objects_speak_louder_than_a_kubeadm_file(tmp_path: Path) -> None:
    root = manifests(tmp_path)
    file = root / "k8s" / "services.yaml"
    file.write_text(
        file.read_text().replace(
            "containers:", "nodeSelector: {eks.amazonaws.com/nodegroup: general}\n      containers:"
        )
    )
    (root / "kubeadm.yaml").write_text(
        "apiVersion: kubeadm.k8s.io/v1beta4\nkind: ClusterConfiguration\n"
    )
    asked = next(r for r in graph(root).resources.values() if r.type == CLUSTER)
    assert asked.attributes["service"].value == "eks"


AUTOMATIC = """
resource aks 'Microsoft.ContainerService/managedClusters@2025-05-01' = {
  name: 'store'
  location: 'eastus'
  sku: {name: 'Automatic', tier: 'Standard'}
  properties: {}
}
"""


def test_aks_automatic_adds_a_fee_for_each_vcpu(tmp_path: Path) -> None:
    root = manifests(tmp_path)
    (root / "aks.bicep").write_text(AUTOMATIC)
    home = "bicep.azurerm_kubernetes_automatic_cluster.aks"
    bare = estimate(graph(root), tmp_path, "azure")
    assert "picks its own nodes" in bare.resource_reasons[home]
    assert bare.resource_states[FRONTEND] == "unpriced"

    found = estimate(graph(root, ClusterChoice(node_type="Standard_D2s_v5")), tmp_path, "azure")
    cost = costs(found)
    fee = 3 * 2 * HOURS * Decimal("0.007841")
    assert cost[f"{CHOICE}#nodes", "automatic_vcpu_hours"] == fee
    assert cost[home, "control_plane_hours"] == HOURS * Decimal("0.16")
    (pool,) = found.clusters[0].pools
    # The fee is part of what the nodes cost, with their machines and Premium disks (P10).
    assert pool.monthly_usd == 3 * (HOURS * D2S + Decimal("19.71")) + fee
    assert found.resource_states[home] == "priced"
