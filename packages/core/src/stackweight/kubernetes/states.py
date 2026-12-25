"""Attributes that tell the engines what a cluster decided about a resource.

A Kubernetes object has no price of its own. :data:`COST_STATE` says where its cost is: known
text means some other resource carries it, and an unknown value means the cost cannot be known
until someone fills in what the reason names. Either way it is never a silent zero.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from stackweight.kubernetes.describe import CHART_TYPES, CUSTOM, WORKLOAD_TYPES
from stackweight.models.resource import Resource
from stackweight.models.values import AttrValue, Source

__all__ = [
    "AVERAGE_NODES",
    "AVERAGE_PODS",
    "CHOICE_TYPE",
    "CLUSTER",
    "COST_STATE",
    "ENTRY_TYPES",
    "NODES_IN_STACK",
    "PLACED_TYPES",
    "PODS_IN_STACK",
    "SERVES",
    "SERVICE",
    "carried",
    "not_known",
    "stand_ins",
    "with_attributes",
]

AVERAGE_NODES: Final = "average_nodes"
"""Set on a node pool by a simulation: how many nodes it had on average."""
AVERAGE_PODS: Final = "average_pods"
"""Set on a workload by a simulation: how many pods it had on average."""
COST_STATE: Final = "cost_state"
"""Where the resource's cost is, or why it is not known."""
CLUSTER: Final = "cluster"
"""The address of the cluster a workload runs on."""
SERVICE: Final = "cluster_service"
"""The service a workload runs on: ``eks``, ``aks``, ``gke`` or ``self-managed``."""
SERVES: Final = "serves"
"""What answers for an Ingress, a Gateway or a Service: its load balancer, or its workloads."""
AUTOMATIC: Final = "automatic"
"""Set on the node pools of an AKS Automatic cluster, whose vCPUs each add a fee."""
NODES_IN_STACK: Final = "nodes_in_stack"
"""Set on a cluster that picks its own nodes when it is known what they are."""
PODS_IN_STACK: Final = "pods_in_stack"
"""Set on a cluster that bills pods when the pods are priced one workload at a time."""
ENTRY_TYPES: Final = frozenset({"kubernetes_gateway", "kubernetes_ingress", "kubernetes_service"})
"""Names that traffic reaches pods by; they do no work themselves."""
CHOICE_TYPE: Final = "kubernetes_cluster"
"""The cluster that a stack's objects need and its code does not declare."""
PLACED_TYPES: Final = (
    WORKLOAD_TYPES
    | CHART_TYPES
    | {
        CHOICE_TYPE,
        CUSTOM,
        "kubernetes_gateway",
        "kubernetes_ingress",
        "kubernetes_node_pool",
        "kubernetes_persistent_volume",
        "kubernetes_persistent_volume_claim",
        "kubernetes_service",
    }
)
"""Types whose cost is somewhere else in the graph; the catalog has no model for them."""


def carried(text: str) -> AttrValue:
    """Return a cost state for a cost that is counted elsewhere, or for no cost."""
    return AttrValue(value=text, source=Source.DERIVED)


def not_known(reason: str) -> AttrValue:
    """Return a cost state for a cost that cannot be known yet."""
    return AttrValue.unknown(reason)


def with_attributes(resource: Resource, added: dict[str, AttrValue]) -> Resource:
    """Return ``resource`` with attributes added or replaced."""
    return resource.model_copy(update={"attributes": {**resource.attributes, **added}})


def stand_ins(address: str, resources: Mapping[str, Resource]) -> list[str]:
    """Return what carries the load sent to ``address``: itself, or what answers for it.

    An Ingress stands for its load balancer, a Service of type LoadBalancer too, and any
    other Service for the workloads it selects. Names are followed one after another, so an
    Ingress served by a controller of the stack ends at that controller's load balancer.
    """
    out: set[str] = set()
    seen: set[str] = set()
    waiting = [address]
    while waiting:
        name = waiting.pop()
        resource = resources.get(name)
        if name in seen or resource is None:
            continue
        seen.add(name)
        served = resource.attributes.get(SERVES) if resource.type in ENTRY_TYPES else None
        if served is not None and isinstance(served.value, list):
            waiting += [str(s) for s in served.value]
        else:
            out.add(name)
    return sorted(out)
