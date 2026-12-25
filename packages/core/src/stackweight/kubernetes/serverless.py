"""What a pod is billed for where pods are billed instead of nodes.

- **EKS on Fargate** (https://docs.aws.amazon.com/eks/latest/userguide/fargate-pod-configuration.html)
  adds 256 MB to the memory a pod asks for and rounds up to the next size Fargate sells; a pod
  that asks for nothing gets the smallest.
- **GKE Autopilot** (https://docs.cloud.google.com/kubernetes-engine/docs/concepts/autopilot-resource-requests)
  bills the requests, after raising them to 50m and 52 MiB and to at least 1 GiB and at most
  6.5 GiB per vCPU. A pod that asks for nothing gets half a vCPU and 2 GiB per container.
- **AKS virtual nodes** (https://learn.microsoft.com/en-us/azure/aks/virtual-nodes) run a pod as an
  Azure container instance, billed for the CPU and memory it asks for. A container that asks for
  nothing gets one vCPU and 1.5 GB, the defaults of container instances
  (https://learn.microsoft.com/en-us/azure/container-instances/container-instances-quickstart).
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any, Final

from stackweight.models.resource import Resource
from stackweight.models.values import AttrValue, JSONValue, Source, Unknown

__all__ = ["POD_BILL_TYPES", "autopilot_size", "fargate_size", "pod_bill"]

POD_BILL_TYPES: Final = {
    "aws": "aws_eks_fargate_pod",
    "azure": "azurerm_kubernetes_virtual_pod",
    "gcp": "google_container_autopilot_pod",
}
"""The type a workload's pods are priced as where a cloud bills pods."""

_FARGATE: Final[tuple[tuple[float, float, float, float], ...]] = (
    (0.5, 1.0, 4.0, 1.0),
    (1.0, 2.0, 8.0, 1.0),
    (2.0, 4.0, 16.0, 1.0),
    (4.0, 8.0, 30.0, 1.0),
    (8.0, 16.0, 60.0, 4.0),
    (16.0, 32.0, 120.0, 8.0),
)
"""vCPUs, least and most memory (GB) and its steps; 0.25 vCPU takes 0.5, 1 or 2."""
_EPSILON: Final = 1e-9


def fargate_size(cpu: float, memory_gib: float) -> tuple[float, float] | None:
    """Return the vCPUs and GB of the size a pod gets; ``None`` when none is large enough."""
    memory = memory_gib + 0.25
    if cpu <= 0.25 + _EPSILON:
        for size in (0.5, 1.0, 2.0):
            if memory <= size + _EPSILON:
                return 0.25, size
    for vcpu, least, most, step in _FARGATE:
        if cpu > vcpu + _EPSILON or memory > most + _EPSILON:
            continue
        steps = math.ceil(max(0.0, memory - least) / step - _EPSILON)
        return vcpu, least + steps * step
    return None


def autopilot_size(
    cpu: float, memory_gib: float, containers: int, *, asks_cpu: bool, asks_memory: bool
) -> tuple[float, float]:
    """Return the vCPUs and GiB Autopilot bills a general-purpose pod for.

    Args:
        cpu: Cores the pod asks for.
        memory_gib: Memory it asks for.
        containers: How many containers it has, for the defaults.
        asks_cpu: Whether the pod gives a CPU request.
        asks_memory: Whether it gives a memory request.
    """
    if not asks_cpu:
        cpu = 0.5 * containers
    if not asks_memory:
        memory_gib = 2.0 * containers
    cpu, memory_gib = max(cpu, 0.05), max(memory_gib, 52 / 1024)
    memory_gib = max(memory_gib, cpu)  # at least 1 GiB for each vCPU
    return max(cpu, memory_gib / 6.5), memory_gib


def _billed(attributes: Mapping[str, Any], cloud: str) -> tuple[float, float] | str:
    """Return the vCPUs and memory one pod is billed for, or why that is not known."""
    cpu, memory = attributes.get("pod_cpu_request"), attributes.get("pod_memory_request_gib")
    for value in (cpu, memory):
        if isinstance(value, Unknown):
            return value.reason_text()
    asked = (float(cpu or 0.0), float(memory or 0.0))
    if cloud == "aws":
        return fargate_size(*asked) or "one pod asks for more than the largest Fargate size"
    containers = attributes.get("containers")
    if cloud == "azure":
        each = len(containers) if isinstance(containers, list) and containers else 1
        return asked[0] or 1.0 * each, asked[1] or 1.5 * each
    return autopilot_size(
        *asked,
        len(containers) if isinstance(containers, list) and containers else 1,
        asks_cpu=asked[0] > 0,
        asks_memory=asked[1] > 0,
    )


def pod_bill(resource: Resource, attributes: Mapping[str, Any], cloud: str) -> Resource:
    """Return the derived resource that prices a workload's pods.

    ``pods`` starts unknown for workloads whose count is not a number of replicas (a
    DaemonSet or a job); the fit fills in the others from the load.
    """
    size = _billed(attributes, cloud)
    pairs: dict[str, JSONValue | Unknown]
    if isinstance(size, str):
        pairs = {"vcpu": Unknown.of(size), "memory_gb": Unknown.of(size)}
    else:
        pairs = {"vcpu": size[0], "memory_gb": size[1]}
    reason = "how many of these pods run on average does not follow from the manifest"
    pairs["pods"] = attributes.get("replicas", Unknown.of(reason))
    if resource.type == "kubernetes_pod":
        pairs["pods"] = 1
    return Resource(
        address=f"{resource.address}#pods",
        provider=cloud,  # type: ignore[arg-type]
        type=POD_BILL_TYPES[cloud],
        name=f"{resource.name}#pods",
        attributes={
            k: AttrValue.unknown(v.reason_text())
            if isinstance(v, Unknown)
            else AttrValue(value=v, source=Source.DERIVED)
            for k, v in pairs.items()
        },
        derived_from=resource.address,
        source_ref=resource.source_ref,
    )
