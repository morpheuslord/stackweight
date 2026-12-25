"""What a node leaves for pods, by the reservations each cloud publishes.

``allocatable = machine - reserved for the kubelet and system - eviction threshold``:

- **EKS** (https://github.com/awslabs/amazon-eks-ami/blob/main/nodeadm/internal/kubelet/config.go):
  CPU 6% of the first core, 1% of the second, 0.5% of the next two and 0.25% of the rest;
  memory 255 MiB + 11 MiB per pod the node can hold, and 100 MiB for eviction. An EC2
  instance's operating system sees less memory than the instance type states; Karpenter's
  published default of 7.5% is taken off first
  (https://karpenter.sh/docs/reference/settings/).
- **GKE** (https://docs.cloud.google.com/kubernetes-engine/docs/concepts/plan-node-sizes): the
  same CPU steps, except 1,060m on shared-core E2 machines; memory 25% of the first 4 GiB, 20%
  of the next 4, 10% of the next 8, 6% of the next 112 and 2% of the rest (255 MiB below
  1 GiB), and 100 MiB for eviction. From 1.36.6 and 1.37.2 it is at most 15 MiB per pod plus
  500 MiB, and at most one vCPU.
- **AKS** (https://learn.microsoft.com/en-us/azure/aks/node-resource-reservations): CPU by a
  table of cores; memory the lesser of 20 MB per pod plus 50 MB and 25%, and 100 MiB for
  eviction. Before 1.29 it is GKE's steps and 750 MiB for eviction.
- **Self-managed**: the kubelet keeps nothing for itself unless it is told to
  (https://kubernetes.io/docs/tasks/administer-cluster/reserve-compute-resources/), only 100 MiB
  for eviction (https://kubernetes.io/docs/concepts/scheduling-eviction/node-pressure-eviction/),
  and takes 110 pods (https://kubernetes.io/docs/setup/best-practices/cluster-large/). On EC2 the
  operating system still sees 7.5% less memory than the type states.
"""

from __future__ import annotations

import itertools
import re
from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any, Final

from stackweight.pricing.source import InstanceSpec
from stackweight.yamlsafe import load_yaml

__all__ = [
    "AWS_MEMORY_OVERHEAD",
    "NodeShape",
    "SystemPods",
    "default_max_pods",
    "eks_max_pods",
    "node_shape",
    "system_pods",
]

AWS_MEMORY_OVERHEAD: Final = 0.075
"""Share of an EC2 instance's memory its operating system does not see (Karpenter's default)."""

_DATA: Final = Path(__file__).with_name("data")
_MIB: Final = 1.0 / 1024.0
_EVICTION_GIB: Final = 100 * _MIB
_OLD_AKS_EVICTION_GIB: Final = 750 * _MIB
_CPU_STEPS: Final = ((1.0, 0.06), (1.0, 0.01), (2.0, 0.005), (float("inf"), 0.0025))
_MEMORY_STEPS: Final = (
    (4.0, 0.25),
    (4.0, 0.20),
    (8.0, 0.10),
    (112.0, 0.06),
    (float("inf"), 0.02),
)
_AKS_CPU: Final = ((1, 0.06), (2, 0.1), (4, 0.14), (8, 0.18), (16, 0.26), (32, 0.42), (64, 0.74))
_SHARED_CORE: Final = ("e2-micro", "e2-small", "e2-medium")
_SHARED_CORE_RESERVED: Final = 1.06
type Version = tuple[int, int, int]
"""A Kubernetes version: major, minor and patch."""

_VERSION: Final = re.compile(r"v?([0-9]{1,3})\.([0-9]{1,4})(?:\.([0-9]{1,5}))?")
_GKE_MAX_PODS: Final = 110
_KUBELET_MAX_PODS: Final = 110
_AKS_MAX_PODS: Final = {"overlay": 250, "azure": 30, "none": 250, "kubenet": 110}


@dataclass(frozen=True, slots=True)
class NodeShape:
    """What one node of a machine type leaves for pods.

    Attributes:
        cpu: Allocatable cores.
        memory_gib: Allocatable memory.
        max_pods: Most pods the node takes, system pods included.
        machine_cpu: The machine's cores.
        machine_memory_gib: The machine's memory.
    """

    cpu: float
    memory_gib: float
    max_pods: int
    machine_cpu: float
    machine_memory_gib: float


@dataclass(frozen=True, slots=True)
class SystemPods:
    """What the cloud's own pods ask for, per node and per cluster."""

    node_cpu: float
    node_memory_gib: float
    node_pods: int
    cluster_cpu: float
    cluster_memory_gib: float
    cluster_pods: int
    what: str
    sources: tuple[str, ...]


@cache
def _eks_table() -> Mapping[str, int]:
    data = load_yaml((_DATA / "eks_max_pods.yaml").read_text("utf-8"))
    return {name: pods for pods, names in data["max_pods"].items() for name in names.split()}


@cache
def system_pods(cloud: str) -> SystemPods:
    """Return what ``cloud``'s own pods ask for.

    ``aws_auto`` is a cluster in EKS Auto Mode, ``self_managed`` one that people run themselves.
    """
    row: Mapping[str, Any] = load_yaml((_DATA / "system_pods.yaml").read_text("utf-8"))[cloud]
    node, cluster = row["per_node"], row["per_cluster"]
    return SystemPods(
        node_cpu=node["cpu"],
        node_memory_gib=node["memory_mib"] * _MIB,
        node_pods=row["pods_per_node"],
        cluster_cpu=cluster["cpu"],
        cluster_memory_gib=cluster["memory_mib"] * _MIB,
        cluster_pods=cluster["pods"],
        what=row["what"],
        sources=tuple(row["sources"]),
    )


def eks_max_pods(instance_type: str, vcpu: int) -> int:
    """Return the pods an EKS node takes: its addresses, capped as managed node groups are."""
    cap = 110 if vcpu < 30 else 250
    return min(cap, _eks_table().get(instance_type, cap))


def default_max_pods(
    cloud: str,
    machine: str,
    vcpu: int,
    attributes: Mapping[str, Any] | None = None,
    *,
    self_managed: bool = False,
) -> int:
    """Return the pods a node takes when the code sets no figure.

    Args:
        cloud: ``aws``, ``azure`` or ``gcp``.
        machine: The machine type.
        vcpu: Its vCPUs.
        attributes: For AKS, the cluster's attributes, whose network plugin decides.
        self_managed: Whether the kubelet runs with its own defaults, not a service's.
    """
    if self_managed:
        return _KUBELET_MAX_PODS
    if cloud == "aws":
        return eks_max_pods(machine, vcpu)
    if cloud == "gcp":
        return _GKE_MAX_PODS
    profile = (attributes or {}).get("network_profile")
    first = profile[0] if isinstance(profile, list) and profile else {}
    first = first if isinstance(first, Mapping) else {}
    if first.get("network_plugin_mode") == "overlay":
        return _AKS_MAX_PODS["overlay"]
    return _AKS_MAX_PODS.get(str(first.get("network_plugin") or "kubenet"), 110)


def _stepped(amount: float, steps: tuple[tuple[float, float], ...]) -> float:
    reserved, left = 0.0, amount
    for width, share in steps:
        part = min(left, width)
        reserved += part * share
        left -= part
        if left <= 0:
            break
    return reserved


def _version(text: str | None) -> Version | None:
    match = _VERSION.match(text or "")
    return (int(match[1]), int(match[2]), int(match[3] or 0)) if match else None


def _aks_cpu(cores: float) -> float:
    for (low, less), (high, more) in itertools.pairwise(_AKS_CPU):
        if cores <= low:
            return less
        if cores < high:
            return less + (more - less) * (cores - low) / (high - low)
    return _AKS_CPU[-1][1]


def _reserved(
    cloud: str,
    machine: str,
    spec: InstanceSpec,
    max_pods: int,
    version: tuple[int, int, int] | None,
    *,
    self_managed: bool,
) -> tuple[float, float]:
    """Return the cores and GiB a node keeps from pods."""
    cpu, memory = float(spec.vcpu), spec.memory_gib
    if self_managed:
        lost = memory * AWS_MEMORY_OVERHEAD if cloud == "aws" else 0.0
        return 0.0, lost + _EVICTION_GIB
    if cloud == "aws":
        lost = memory * AWS_MEMORY_OVERHEAD + (255 + 11 * max_pods) * _MIB
        return _stepped(cpu, _CPU_STEPS), lost + _EVICTION_GIB
    if cloud == "azure":
        if version is not None and version < (1, 29, 0):
            return _aks_cpu(cpu), _stepped(memory, _MEMORY_STEPS) + _OLD_AKS_EVICTION_GIB
        kept = min((20 * max_pods + 50) * _MIB, memory * 0.25)
        return _aks_cpu(cpu), kept + _EVICTION_GIB
    capped = version is not None and ((1, 36, 6) <= version < (1, 37, 0) or version >= (1, 37, 2))
    kept = _stepped(memory, _MEMORY_STEPS) if memory >= 1 else 255 * _MIB
    if capped:
        kept = min(kept, (15 * max_pods + 500) * _MIB)
    if machine in _SHARED_CORE:
        return _SHARED_CORE_RESERVED, kept + _EVICTION_GIB
    share = _stepped(cpu, _CPU_STEPS)
    return min(share, 1.0) if capped else share, kept + _EVICTION_GIB


def node_shape(
    cloud: str,
    machine: str,
    spec: InstanceSpec,
    max_pods: int,
    version: str | None = None,
    *,
    self_managed: bool = False,
) -> NodeShape:
    """Return what a node of ``machine`` leaves for pods.

    Args:
        cloud: ``aws``, ``azure`` or ``gcp``.
        machine: The machine type.
        spec: Its published size.
        max_pods: The most pods it takes.
        version: The cluster's Kubernetes version, when the code gives one.
        self_managed: Whether the kubelet runs with its own defaults, not a service's.
    """
    cpu, memory = _reserved(
        cloud, machine, spec, max_pods, _version(version), self_managed=self_managed
    )
    return NodeShape(
        cpu=round(max(0.0, spec.vcpu - cpu), 6),
        memory_gib=round(max(0.0, spec.memory_gib - memory), 6),
        max_pods=max_pods,
        machine_cpu=float(spec.vcpu),
        machine_memory_gib=spec.memory_gib,
    )
