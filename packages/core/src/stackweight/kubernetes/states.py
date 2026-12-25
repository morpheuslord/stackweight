"""Attributes that tell the engines what a cluster decided about a resource.

A Kubernetes object has no price of its own. :data:`COST_STATE` says where its cost is: known
text means some other resource carries it, and an unknown value means the cost cannot be known
until someone fills in what the reason names. Either way it is never a silent zero.
"""

from __future__ import annotations

from typing import Final

from stackweight.kubernetes.describe import CHART_TYPES, CUSTOM, WORKLOAD_TYPES
from stackweight.models.resource import Resource
from stackweight.models.values import AttrValue, Source

__all__ = [
    "CHOICE_TYPE",
    "CLUSTER",
    "COST_STATE",
    "PLACED_TYPES",
    "carried",
    "not_known",
    "with_attributes",
]

COST_STATE: Final = "cost_state"
"""Where the resource's cost is, or why it is not known."""
CLUSTER: Final = "cluster"
"""The address of the cluster a workload runs on."""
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
