"""The services that run Kubernetes: EKS, AKS, GKE, or nobody but yourself.

Kubernetes is one product under several names. Amazon sells it as EKS, Microsoft as AKS and
Google as GKE, and anyone can install it on machines of their own with kubeadm, k3s or RKE2.
Which one a workload runs on decides what is billed (a control plane, a fee per node, pods), how
much of a node is left for pods, how many pods fit on it, and what a Service of type LoadBalancer
costs.

The objects themselves often give the service away. :func:`clue_in` finds what does, so that the
assumption can be shown with its reason.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Final, Literal

from stackweight.models.resource import Resource

__all__ = [
    "CLOUD_OF",
    "OWN_HARDWARE",
    "SELF_MANAGED",
    "SERVICE_NAMES",
    "Clue",
    "ServiceName",
    "clue_in",
    "managed_service",
    "service_label",
]

type ServiceName = Literal["eks", "aks", "gke", "self-managed"]

SELF_MANAGED: Final = "self-managed"
OWN_HARDWARE: Final = "own"
"""The cloud of a cluster on machines that no provider bills by the hour."""
CLOUD_OF: Final[Mapping[str, str]] = {"eks": "aws", "aks": "azure", "gke": "gcp"}
"""The cloud of each managed service."""
SERVICE_NAMES: Final[Mapping[str, str]] = {
    "eks": "Amazon EKS",
    "aks": "Azure AKS",
    "gke": "Google GKE",
    SELF_MANAGED: "self-managed Kubernetes",
}
"""What each service is called."""
_CLOUD_NAMES: Final = {"aws": "AWS", "azure": "Azure", "gcp": "Google Cloud"}


def service_label(service: str, cloud: str) -> str:
    """Return what to call a cluster: its service, or where a self-managed one runs."""
    if service != SELF_MANAGED:
        return SERVICE_NAMES[service]
    if cloud == OWN_HARDWARE:
        return "self-managed, own hardware"
    return f"self-managed, on {_CLOUD_NAMES.get(cloud, cloud)}"


def managed_service(cloud: str) -> ServiceName:
    """Return the managed service of a cloud; ``self-managed`` where there is none."""
    names: dict[str, ServiceName] = {"aws": "eks", "azure": "aks", "gcp": "gke"}
    return names.get(cloud, "self-managed")


@dataclass(frozen=True, slots=True)
class Clue:
    """What objects say about the cluster they are made for.

    Attributes:
        cloud: The cloud, when they show it.
        service: The service, when they show it.
        cloud_why: What shows the cloud.
        service_why: What shows the service.
    """

    cloud: str | None = None
    service: ServiceName | None = None
    cloud_why: str = ""
    service_why: str = ""


type _Sign = tuple[str, str | None, ServiceName | None]
"""A name or its beginning, the cloud it shows and the service it shows."""

_PROVISIONERS: Final[tuple[_Sign, ...]] = (
    # The drivers of a cloud's disks also run on clusters that people manage on its machines.
    ("ebs.csi.eks.amazonaws.com", "aws", "eks"),
    ("ebs.csi.aws.com", "aws", None),
    ("efs.csi.aws.com", "aws", None),
    ("kubernetes.io/aws-ebs", "aws", None),
    ("disk.csi.azure.com", "azure", None),
    ("file.csi.azure.com", "azure", None),
    ("kubernetes.io/azure-disk", "azure", None),
    ("pd.csi.storage.gke.io", "gcp", None),
    ("kubernetes.io/gce-pd", "gcp", None),
    ("rancher.io/local-path", None, "self-managed"),
    ("microk8s.io/hostpath", None, "self-managed"),
)
_CLASSES: Final[tuple[_Sign, ...]] = (
    ("alb", "aws", None),
    ("amazon-vpc-lattice", "aws", None),
    ("gce", "gcp", "gke"),
    ("gke-", "gcp", "gke"),
    ("webapprouting.kubernetes.azure.com", "azure", "aks"),
    ("azure-application-gateway", "azure", "aks"),
    ("azure-alb-", "azure", "aks"),
)
"""Classes that only one cloud's own controller answers to."""
_ANNOTATIONS: Final[tuple[_Sign, ...]] = (
    ("alb.ingress.kubernetes.io/", "aws", None),
    ("service.beta.kubernetes.io/aws-", "aws", None),
    ("eks.amazonaws.com/", "aws", "eks"),
    ("service.beta.kubernetes.io/azure-", "azure", None),
    ("azure.workload.identity/", "azure", None),
    ("networking.gke.io/", "gcp", "gke"),
    ("cloud.google.com/", "gcp", "gke"),
    ("iam.gke.io/", "gcp", "gke"),
    ("metallb.io/", None, "self-managed"),
    ("metallb.universe.tf/", None, "self-managed"),
    ("kube-vip.io/", None, "self-managed"),
)
_NODE_LABELS: Final[tuple[_Sign, ...]] = (
    ("eks.amazonaws.com/", "aws", "eks"),
    ("alpha.eksctl.io/", "aws", "eks"),
    ("karpenter.k8s.aws/", "aws", None),
    ("kubernetes.azure.com/", "azure", "aks"),
    ("cloud.google.com/gke-", "gcp", "gke"),
)
"""Labels that a service puts on its nodes, asked for by a node selector."""
_GROUPS: Final[tuple[_Sign, ...]] = (
    ("metallb.io", None, "self-managed"),
    ("helm.cattle.io", None, "self-managed"),
    ("k3s.cattle.io", None, "self-managed"),
    ("kubeadm.k8s.io", None, "self-managed"),
)
"""API groups of what only a cluster of one's own has: MetalLB, k3s, RKE2 and kubeadm."""


def _shown(resource: Resource) -> Iterable[tuple[str, tuple[_Sign, ...], str]]:
    """Yield each name an object holds, with the signs to look for and how to say it."""

    def value(name: str) -> object:
        found = resource.attributes.get(name)
        return found.value if found is not None else None

    given = value("provisioner")
    if isinstance(given, str):
        yield given, _PROVISIONERS, f"{resource.name} uses {given}"
    for name in ("ingress_class", "gateway_class"):
        given = value(name)
        if isinstance(given, str):
            yield given, _CLASSES, f"{resource.name} uses the class {given}"
    given = value("api_group")
    if isinstance(given, str):
        yield given.partition("/")[0], _GROUPS, f"{resource.name} is of {given}"
    for name, signs, words in (
        ("annotations", _ANNOTATIONS, "is annotated"),
        ("node_selector", _NODE_LABELS, "asks for nodes labelled"),
    ):
        kept = value(name)
        for key in kept if isinstance(kept, dict) else ():
            yield key, signs, f"{resource.name} {words} {key}"


def clue_in(resources: Iterable[Resource]) -> Clue:
    """Return what objects show of their cluster; nothing where they disagree."""
    clouds: dict[str, str] = {}
    services: dict[ServiceName, str] = {}
    for resource in resources:
        for shown, signs, why in _shown(resource):
            found = next((s for s in signs if shown.startswith(s[0])), None)
            if found is None:
                continue
            if found[1] is not None:
                clouds.setdefault(found[1], why)
            if found[2] is not None:
                services.setdefault(found[2], why)
    cloud, cloud_why = next(iter(clouds.items())) if len(clouds) == 1 else (None, "")
    service, service_why = next(iter(services.items())) if len(services) == 1 else (None, "")
    if service is not None and cloud is not None and CLOUD_OF.get(service, cloud) != cloud:
        return Clue()
    return Clue(cloud, service, cloud_why, service_why)
