"""Node pools that Karpenter runs, in an EKS cluster of your own or in EKS Auto Mode.

A Karpenter ``NodePool`` names no machine and no count, only what the machines must be like.
It becomes an ``aws_eks_node_group`` whose count the pods decide and whose machine type is
picked from the price list when the pods are packed (:mod:`stackweight.kubernetes.machines`),
so its nodes are priced, drawn and compared like any other pool's.

EKS Auto Mode is Karpenter run by AWS. Its two built-in pools take on-demand C, M and R types
of generation 5 or newer; ``general-purpose`` runs amd64, and ``system`` is kept for critical
add-ons (https://docs.aws.amazon.com/eks/latest/userguide/set-builtin-node-pools.html). AWS adds
a management fee an hour for each of its nodes.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any, Final

from stackweight.catalog.activation import plain_attributes
from stackweight.kubernetes.pods import as_list, mapping, mappings, text_map
from stackweight.kubernetes.pools import CLUSTER_TYPES, MACHINE_RULES, Cluster
from stackweight.models.resource import Resource
from stackweight.models.values import AttrValue, JSONValue, Source

__all__ = ["NODE_CLASS", "NODE_POOL", "karpenter_groups", "picks_nodes"]

NODE_POOL: Final = "kubernetes_node_pool"
NODE_CLASS: Final = "kubernetes_node_class"
_CAPACITY: Final = "karpenter.sh/capacity-type"
_ZONE: Final = "topology.kubernetes.io/zone"
_AUTO_GROUP: Final = "eks.amazonaws.com"
_PICKS: Final = "Karpenter picks the machine when the pods are known"
_DISK: Final = (
    "the node class sets no volume, or is not in the stack; 20 GiB is what Karpenter gives a "
    "node of Amazon Linux 2023"
)
_AUTO_DISK: Final = (
    "the node class sets no size, or is not in the stack; 80 GiB is what the AWS documentation "
    "shows for EKS Auto Mode"
)
_SPOT: Final = (
    "its NodePool allows spot nodes, whose price changes all day and is lower; on-demand prices "
    "are the most it can cost"
)
_AUTO_RULES: Final[tuple[Mapping[str, JSONValue], ...]] = (
    {"key": f"{_AUTO_GROUP}/instance-category", "operator": "In", "values": ["c", "m", "r"]},
    {"key": f"{_AUTO_GROUP}/instance-generation", "operator": "Gte", "values": ["5"]},
    {"key": _CAPACITY, "operator": "In", "values": ["on-demand"]},
)
_BOTH: Final[Mapping[str, JSONValue]] = {
    "key": "kubernetes.io/arch",
    "operator": "In",
    "values": ["amd64", "arm64"],
}


def picks_nodes(resource: Resource) -> bool:
    """Whether ``resource`` is a NodePool whose machines are EC2 instances."""
    if resource.type != NODE_POOL:
        return False
    group = resource.attributes.get("node_class_group")
    return group is None or group.value in ("karpenter.k8s.aws", _AUTO_GROUP)


def _values(rules: Iterable[Mapping[str, Any]], key: str) -> list[str] | None:
    """Return the values the rules allow for ``key``; ``None`` when they do not limit it."""
    for rule in rules:
        if rule.get("key") == key and rule.get("operator") == "In":
            return [str(v) for v in as_list(rule.get("values"))]
    return None


def _group(
    address: str,
    name: str,
    cluster: Cluster,
    home: Resource,
    source: Resource,
    attributes: Mapping[str, Any],
    node_class: Mapping[str, Any],
    *,
    auto: bool,
) -> Resource:
    rules = [dict(r) for r in mappings(attributes.get("requirements"))]
    capacity = _values(rules, _CAPACITY)
    only_spot = capacity is not None and "spot" in capacity and "on-demand" not in capacity
    may_spot = capacity is None or "spot" in capacity
    labels = {str(k): str(v) for k, v in text_map(attributes.get("node_labels")).items()}
    for rule in rules:
        values = as_list(rule.get("values"))
        if rule.get("operator") == "In" and len(values) == 1:
            labels.setdefault(str(rule.get("key")), str(values[0]))
    labels["karpenter.sh/nodepool"] = name
    count = attributes.get("replicas")
    fixed = isinstance(count, int | float)
    scaling: dict[str, JSONValue] = {"min_size": 0, "max_size": attributes.get("nodes_limit")}
    if fixed:
        scaling = {"desired_size": count}
    disk, kind = node_class.get("volume_gib"), node_class.get("volume_type")
    known = isinstance(disk, int | float)
    usual = 80 if auto else 20

    def derived(value: JSONValue, reason: str | None = None) -> AttrValue:
        source = Source.DERIVED if reason is None else Source.ASSUMED
        return AttrValue(value=value, source=source, reason=reason)

    made: dict[str, AttrValue] = {
        "cluster_name": derived(cluster.name or cluster.address),
        "instance_types": AttrValue.unknown(_PICKS),
        "scaling_config": derived([scaling]),
        "sized_by_pods": derived(not fixed),
        "capacity_type": derived(
            "SPOT" if only_spot else "ON_DEMAND", _SPOT if may_spot and not only_spot else None
        ),
        "disk_size": derived(disk) if known else derived(usual, _AUTO_DISK if auto else _DISK),
        "labels": derived(dict(labels)),
        "taint": derived(attributes.get("taints") or []),
        MACHINE_RULES: derived([*rules]),
        "auto_mode": derived(auto),
        "pool_weight": derived(_weight(attributes)),
    }
    if isinstance(kind, str):
        made["disk_volume_type"] = derived(kind)
    if auto:
        made["max_pods"] = derived(110)
    for limit in ("cpu_limit", "memory_limit_gib"):
        if isinstance(attributes.get(limit), int | float):
            made[limit] = derived(attributes[limit])
    # Karpenter takes nodes away at once unless the NodePool gives a time.
    # https://github.com/kubernetes-sigs/karpenter/blob/main/pkg/apis/v1/nodepool.go
    idle = attributes.get("consolidate_after_s")
    made["node_idle_s"] = derived(idle if isinstance(idle, int | float) else 0.0)
    made["nodes_at_once"] = derived(attributes.get("disrupted_share", 0.1))
    if attributes.get("only_empty") is True:
        made["only_empty"] = derived(True)
    placement = home.placement
    zones = _values(rules, _ZONE)
    if zones:
        chosen: list[JSONValue] = [*zones]
        placement = placement.model_copy(update={"zone": derived(chosen)})
    return Resource(
        address=address,
        provider="aws",
        type="aws_eks_node_group",
        name=name,
        attributes=made,
        placement=placement,
        derived_from=source.address,
        source_ref=source.source_ref,
    )


def karpenter_groups(
    cluster: Cluster, home: Resource, objects: Iterable[Resource]
) -> list[Resource]:
    """Return a node group for each pool Karpenter runs in ``cluster``.

    Args:
        cluster: The cluster.
        home: Its resource, whose subnets the nodes use.
        objects: The Kubernetes objects applied to it.
    """
    if cluster.cloud != CLUSTER_TYPES["aws_eks_cluster"] or cluster.pods_only:
        return []
    listed = list(objects)
    classes = {
        str(facts.get("name") or r.name): facts
        for r in listed
        if r.type == NODE_CLASS
        for facts in (plain_attributes(r.attributes),)
    }
    out: list[Resource] = []
    for resource in sorted((r for r in listed if picks_nodes(r)), key=lambda r: r.address):
        attributes = plain_attributes(resource.attributes)
        auto = attributes.get("node_class_group") == _AUTO_GROUP
        node_class = classes.get(str(attributes.get("node_class")), {})
        name = str(attributes.get("name") or resource.name)
        address = f"{resource.address}#nodes"
        out.append(
            _group(address, name, cluster, home, resource, attributes, node_class, auto=auto)
        )
    if cluster.auto_mode:
        out += _built_in(cluster, home)
    return out


def _weight(attributes: Mapping[str, Any]) -> float:
    value = attributes.get("weight")
    return float(value) if isinstance(value, int | float) else 0.0


def _built_in(cluster: Cluster, home: Resource) -> list[Resource]:
    blocks = mappings(cluster.attributes.get("compute_config"))
    named = mapping(blocks[0]).get("node_pools") if blocks else None
    names = [n for n in named if isinstance(n, str)] if isinstance(named, list) else []
    out = []
    for name in ("general-purpose", "system"):
        if name not in names:
            continue
        system = name == "system"
        attributes: dict[str, Any] = {
            "requirements": [*_AUTO_RULES, *([_BOTH] if system else [])],
            "taints": [{"key": "CriticalAddonsOnly", "effect": "NoSchedule"}] if system else [],
        }
        address = f"{cluster.address}#{name.replace('-', '_')}"
        out.append(_group(address, name, cluster, home, home, attributes, {}, auto=True))
    return out
