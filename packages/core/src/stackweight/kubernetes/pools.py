"""The clusters a stack declares and the node pools they run, from any of the clouds.

A pool is an ``aws_eks_node_group``, an AKS cluster's default pool or an extra one, a GKE
cluster's default pool or a ``google_container_node_pool``. Whatever its cloud, it becomes a
:class:`NodePool`: a machine type, how many nodes it has and may have, and the labels and
taints that decide which pods it takes. :func:`with_nodes` writes a node count back into the
resource the way its cost model reads it, so the nodes are priced once, where they are
declared.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field, replace
from typing import Any, Final

from stackweight.catalog.activation import plain_attributes
from stackweight.kubernetes.pods import mapping, mappings, text_map
from stackweight.kubernetes.services import OWN_HARDWARE, ServiceName, managed_service
from stackweight.models.graph import Edge
from stackweight.models.resource import Resource
from stackweight.models.values import AttrValue, JSONValue, Source, Unknown
from stackweight.pricing.source import InstanceSpec

__all__ = [
    "CLUSTER_TYPES",
    "CONTROL_PLANE_TAINT",
    "MACHINE_RULES",
    "NODE_ROLE",
    "OWN_NODES",
    "PICKED",
    "Cluster",
    "FargateRule",
    "NodePool",
    "find_clusters",
    "is_arm",
    "known_list",
    "own_pool",
    "read_node_group",
    "read_pool",
    "with_nodes",
]

CLUSTER_TYPES: Final = {
    "aws_eks_cluster": "aws",
    "azurerm_kubernetes_automatic_cluster": "azure",
    "azurerm_kubernetes_cluster": "azure",
    "google_container_cluster": "gcp",
}
"""Types that are a cluster, and their cloud."""

_POOL_TYPES: Final = {
    "aws_eks_node_group": "cluster_name",
    "aws_eks_fargate_profile": "cluster_name",
    "azurerm_kubernetes_cluster_node_pool": "kubernetes_cluster_id",
    "google_container_node_pool": "cluster",
}
"""Each pool type and its attribute that names the cluster."""

CONTROL_PLANE_TAINT: Final = ("node-role.kubernetes.io/control-plane", "", "NoSchedule")
"""Keeps pods off the control plane machines that kubeadm sets up."""
MACHINE_RULES: Final = "machine_rules"
"""Attribute of a node group that Karpenter runs: what its machines must be like."""
NODE_ROLE: Final = "node_role"
"""Attribute of machines that a person described as nodes: ``control-plane`` or ``worker``."""
OWN_NODES: Final = "kubernetes_own_node_pool"
"""Machines of the person's own that no provider bills."""
PICKED: Final = "the type that carries these pods for the least, as Karpenter picks"
"""Why a machine type is an assumption."""
_GROUP_COUNTS: Final = {
    "aws_autoscaling_group": "desired_capacity",
    "azurerm_linux_virtual_machine_scale_set": "instances",
    "google_compute_instance_group_manager": "target_size",
    "google_compute_region_instance_group_manager": "target_size",
}
"""How many machines a group has, by type."""
_REGION: Final = re.compile(r"^[a-z]+-[a-z]+[0-9]+$")
_GKE_ZONES: Final = 3
_EFFECTS: Final = {
    "NO_SCHEDULE": "NoSchedule",
    "NO_EXECUTE": "NoExecute",
    "PREFER_NO_SCHEDULE": "PreferNoSchedule",
}
_AWS_ARM: Final = re.compile(r"^(?:a1|[a-z]+[0-9]+g[a-z0-9]*|x2g|g5g|im4gn|is4gen)\.")
_AZURE_ARM: Final = re.compile(r"^standard_[a-z]+[0-9]+(?:-[0-9]+)?[a-z]*p[a-z]*(?:_|$)", re.I)
_GCP_ARM: Final = ("t2a-", "c4a-", "n4a-", "a4x-")


def is_arm(cloud: str, machine: str) -> bool:
    """Whether a machine type has Arm processors."""
    if cloud == "aws":
        return _AWS_ARM.match(machine) is not None
    if cloud == "azure":
        return _AZURE_ARM.match(machine) is not None
    return machine.startswith(_GCP_ARM)


@dataclass(frozen=True, slots=True)
class FargateRule:
    """Pods an EKS Fargate profile takes: a namespace and labels they must carry."""

    namespace: str
    labels: Mapping[str, str]
    profile: str


@dataclass(frozen=True, slots=True)
class NodePool:
    """One group of identical nodes.

    Attributes:
        address: The resource that declares it.
        cloud: Its cloud.
        machine: The machine type, unknown with a reason when the code does not say.
        count: Nodes the code asks for in all zones together; ``None`` when it leaves the
            number to the autoscaler, unknown when it cannot be read.
        low: Fewest nodes, when a range is set.
        high: Most nodes, when a range is set.
        autoscaled: Whether something keeps the count between ``low`` and ``high``.
        assumed: Why ``autoscaled`` is an assumption, when it is one.
        zones: How many zones the nodes are spread over.
        zone_names: Their names, when known.
        labels: Labels of its nodes.
        taints: ``(key, value, effect)`` of its nodes.
        max_pods: Pods per node set in the code.
        windows: Whether the nodes run Windows.
        spot: Whether the nodes are spot instances.
        rules: What a machine must be like, when Karpenter picks it; ``None`` when the code
            names the machine.
        cpu_limit: Most cores the pool may run, with ``rules``.
        memory_limit_gib: Most memory it may run, with ``rules``.
        weight: Pools with a higher weight are used first, with ``rules``.
        self_managed: Whether the machines are the person's own to run, not a managed service's.
        idle_after: Seconds without need before one of its nodes goes, where the code says so.
        at_once: The share of its nodes that may go at once; a negative number is a count.
        only_empty: Whether a node only goes when no pod is left on it.
        size: The size of one node, for machines that no price list names.
        steady: Whether the nodes the busiest hour needs run all day, as nothing sizes them.
    """

    address: str
    cloud: str
    machine: str | Unknown
    count: float | Unknown | None
    low: int | None = None
    high: int | None = None
    autoscaled: bool = False
    assumed: str | None = None
    zones: int = 1
    zone_names: tuple[str, ...] = ()
    labels: Mapping[str, str] = field(default_factory=dict)
    taints: tuple[tuple[str, str, str], ...] = ()
    max_pods: int | None = None
    windows: bool = False
    spot: bool = False
    rules: tuple[Mapping[str, Any], ...] | None = None
    cpu_limit: float | None = None
    memory_limit_gib: float | None = None
    weight: float = 0.0
    self_managed: bool = False
    idle_after: float | None = None
    at_once: float | None = None
    only_empty: bool = False
    size: InstanceSpec | None = None
    steady: bool = False


@dataclass(slots=True)
class Cluster:
    """A cluster and what runs its pods.

    Attributes:
        address: The cluster's resource.
        cloud: Its cloud.
        name: The name the cloud knows it by, when the code gives one.
        attributes: Its plain attributes.
        pools: Its node pools, in address order.
        fargate: The pods its Fargate profiles take.
        pods_only: Whether pods are billed and there are no nodes to size (GKE Autopilot).
        auto_mode: Whether EKS Auto Mode picks the nodes.
        service: Who runs the control plane: ``eks``, ``aks``, ``gke`` or ``self-managed``.
        distribution: How a self-managed cluster was installed, when that is known.
        virtual_nodes: Whether AKS virtual nodes may run pods, as container instances.
        automatic: Whether it is AKS Automatic, which adds a fee for each vCPU of its nodes.
    """

    address: str
    cloud: str
    name: str | None
    attributes: Mapping[str, Any]
    pools: list[NodePool] = field(default_factory=list)
    fargate: list[FargateRule] = field(default_factory=list)
    pods_only: bool = False
    auto_mode: bool = False
    service: ServiceName = "self-managed"
    distribution: str | None = None
    virtual_nodes: bool = False
    automatic: bool = False

    @property
    def version(self) -> str | None:
        """The Kubernetes version the code asks for."""
        for key in ("version", "kubernetes_version", "min_master_version"):
            value = self.attributes.get(key)
            if isinstance(value, str) and value:
                return value
        return None


def known_list(value: AttrValue) -> list[str]:
    """Return a placement value as names; empty when unknown."""
    if value.is_unknown:
        return []
    values = value.value if isinstance(value.value, list) else [value.value]
    return [v for v in values if isinstance(v, str)]


def _whole(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return max(0, int(value))


def _number(value: object, what: str) -> float | Unknown | None:
    if value is None or isinstance(value, Unknown):
        return value
    if isinstance(value, bool) or not isinstance(value, int | float):
        return Unknown.of(f"{what} is not a number")
    return max(0.0, float(value))


def _known(value: object) -> float | None:
    known = isinstance(value, int | float) and not isinstance(value, bool)
    return float(value) if known else None  # type: ignore[arg-type]


def _text(value: object, what: str) -> str | Unknown:
    if isinstance(value, Unknown):
        return value
    return value if isinstance(value, str) and value else Unknown.of(f"{what} is not set")


def _labels(value: object) -> dict[str, str]:
    return {k: str(v) for k, v in text_map(value).items()}


def _first(value: object) -> Mapping[str, Any]:
    if isinstance(value, Mapping):
        return value
    blocks = mappings(value)
    return blocks[0] if blocks else {}


def _taints(value: object) -> tuple[tuple[str, str, str], ...]:
    """Read ``{key, value, effect}`` blocks, or AKS's ``key=value:effect`` texts."""
    out: list[tuple[str, str, str]] = []
    for item in value if isinstance(value, list) else []:
        if isinstance(item, Mapping) and isinstance(item.get("key"), str):
            effect = str(item.get("effect") or "")
            out.append((item["key"], str(item.get("value") or ""), _EFFECTS.get(effect, effect)))
        elif isinstance(item, str):
            pair, _, effect = item.rpartition(":")
            key, _, given = pair.partition("=")
            out.append((key, given, effect))
    return tuple(out)


def read_node_group(resource: Resource) -> NodePool:
    """Return the pool an ``aws_eks_node_group`` declares."""
    attributes = plain_attributes(resource.attributes)
    scaling = attributes.get("scaling_config")
    if isinstance(scaling, Unknown):
        count: float | Unknown | None = scaling
        low = high = None
    else:
        block = _first(scaling)
        count = _number(block.get("desired_size"), "desired_size")
        low, high = _whole(block.get("min_size")), _whole(block.get("max_size"))
    types = attributes.get("instance_types")
    machine = _text(types[0] if isinstance(types, list) and types else types, "instance type")
    zones = known_list(resource.placement.zone)
    subnets = len(known_list(resource.placement.subnet_id))
    rules = attributes.get(MACHINE_RULES)
    name = attributes.get("node_group_name")
    labels = _labels(attributes.get("labels"))
    spot = attributes.get("capacity_type") == "SPOT"
    labels |= {"eks.amazonaws.com/capacityType": "SPOT" if spot else "ON_DEMAND"}
    if isinstance(name, str):
        labels["eks.amazonaws.com/nodegroup"] = name
    return NodePool(
        address=resource.address,
        cloud="aws",
        machine=machine,
        count=count,
        low=low,
        high=high,
        autoscaled=attributes.get("sized_by_pods") is True,
        zones=len(zones) or subnets or 1,
        zone_names=tuple(zones),
        labels=labels,
        taints=_taints(attributes.get("taint")),
        max_pods=_whole(attributes.get("max_pods")) or None,
        windows=str(attributes.get("ami_type") or "").startswith("WINDOWS"),
        spot=spot,
        rules=tuple(mappings(rules)) if isinstance(rules, list) else None,
        cpu_limit=_known(attributes.get("cpu_limit")),
        memory_limit_gib=_known(attributes.get("memory_limit_gib")),
        weight=_known(attributes.get("pool_weight")) or 0.0,
        idle_after=_known(attributes.get("node_idle_s")),
        at_once=_known(attributes.get("nodes_at_once")),
        only_empty=attributes.get("only_empty") is True,
    )


def own_pool(resource: Resource, *, control_plane: bool = False, tainted: bool = False) -> NodePool:
    """Return the pool of a person's own hardware, whose size they gave.

    Hardware does not come and go with the hour: when nobody says how many machines there are,
    the busiest hour decides.
    """
    attributes = plain_attributes(resource.attributes)
    cpu, memory = _known(attributes.get("node_cpu")), _known(attributes.get("node_memory_gib"))
    size = InstanceSpec(
        vcpu=max(1, round(cpu or 1)), memory_gib=memory or 0.0, network_gbps=None, ebs_mbps=None
    )
    sized = attributes.get("sized_by_pods") is True
    return NodePool(
        address=resource.address,
        cloud=OWN_HARDWARE,
        machine=f"{cpu or 0:g} cores, {memory or 0:g} GiB",
        count=_number(attributes.get("node_count"), "node_count"),
        autoscaled=sized,
        labels={CONTROL_PLANE_TAINT[0]: ""} if control_plane else {},
        taints=(CONTROL_PLANE_TAINT,) if tainted else (),
        self_managed=True,
        size=size,
        steady=sized,
    )


def _azure(address: str, block: Mapping[str, Any]) -> NodePool:
    on = block.get("auto_scaling_enabled", block.get("enable_auto_scaling")) is True
    zones = block.get("zones")
    names = tuple(str(z) for z in zones) if isinstance(zones, list) else ()
    labels = _labels(block.get("node_labels"))
    name = block.get("name")
    if isinstance(name, str):
        labels |= {"agentpool": name, "kubernetes.azure.com/agentpool": name}
    spot = block.get("priority") == "Spot"
    taints = _taints(block.get("node_taints"))
    if block.get("only_critical_addons_enabled") is True:
        taints = (*taints, ("CriticalAddonsOnly", "true", "NoSchedule"))
    if spot:
        labels["kubernetes.azure.com/scalesetpriority"] = "spot"
        taints = (*taints, ("kubernetes.azure.com/scalesetpriority", "spot", "NoSchedule"))
    return NodePool(
        address=address,
        cloud="azure",
        machine=_text(block.get("vm_size"), "VM size"),
        count=_number(block.get("node_count"), "node_count"),
        low=_whole(block.get("min_count")) if on else None,
        high=_whole(block.get("max_count")) if on else None,
        autoscaled=on,
        zones=len(names) or 1,
        zone_names=names,
        labels=labels,
        taints=taints,
        max_pods=_whole(block.get("max_pods")) or None,
        windows=block.get("os_type") == "Windows",
        spot=spot,
    )


def _gke_zones(attributes: Mapping[str, Any]) -> tuple[int, tuple[str, ...]]:
    names = attributes.get("node_locations")
    if isinstance(names, list) and names and all(isinstance(n, str) for n in names):
        return len(names), tuple(names)
    location = attributes.get("location")
    if isinstance(location, str) and not _REGION.match(location):
        return 1, (location,)
    return _GKE_ZONES, ()


def _google(
    address: str, attributes: Mapping[str, Any], count: object, *, name: object
) -> NodePool:
    """Read a pool; GKE counts nodes per zone, so counts are multiplied by the zones."""
    zones, names = _gke_zones(attributes)
    config = _first(attributes.get("node_config"))
    scaling = _first(attributes.get("autoscaling"))
    low, high = _whole(scaling.get("min_node_count")), _whole(scaling.get("max_node_count"))
    total_low = _whole(scaling.get("total_min_node_count"))
    total_high = _whole(scaling.get("total_max_node_count"))
    given = _number(count, "node_count")
    spot = config.get("spot") is True or config.get("preemptible") is True
    labels = _labels(config.get("labels"))
    if isinstance(name, str):
        labels["cloud.google.com/gke-nodepool"] = name
    if spot:
        labels["cloud.google.com/gke-spot"] = "true"
    return NodePool(
        address=address,
        cloud="gcp",
        machine=_text(config.get("machine_type"), "machine type"),
        count=given * zones if isinstance(given, float) else given,
        low=total_low if total_low is not None else (low * zones if low is not None else None),
        high=total_high if total_high is not None else (high * zones if high is not None else None),
        autoscaled=bool(scaling),
        zones=zones,
        zone_names=names,
        labels=labels,
        taints=_taints(config.get("taint")),
        max_pods=_whole(attributes.get("max_pods_per_node")) or None,
        spot=spot,
    )


def _cluster(resource: Resource) -> Cluster:
    attributes = plain_attributes(resource.attributes)
    cloud = CLUSTER_TYPES[resource.type]
    name = attributes.get("name")
    made = Cluster(
        resource.address,
        cloud,
        name if isinstance(name, str) else None,
        attributes,
        service=managed_service(cloud),
        virtual_nodes=bool(_first(attributes.get("aci_connector_linux"))),
        automatic=resource.type == "azurerm_kubernetes_automatic_cluster",
    )
    if cloud == "azure" and _first(attributes.get("default_node_pool")):
        made.pools.append(_azure(resource.address, _first(attributes["default_node_pool"])))
    elif cloud == "gcp":
        made.pods_only = attributes.get("enable_autopilot") is True
        if not made.pods_only and attributes.get("remove_default_node_pool") is not True:
            count = attributes.get("initial_node_count")
            made.pools.append(_google(resource.address, attributes, count, name="default-pool"))
    elif cloud == "aws":
        made.auto_mode = _first(attributes.get("compute_config")).get("enabled") is True
    return made


def read_pool(resource: Resource, cluster: Cluster) -> NodePool:
    """Return the nodes that a node pool resource of any cloud adds to ``cluster``."""
    attributes = plain_attributes(resource.attributes)
    if resource.type == "aws_eks_node_group":
        return read_node_group(resource)
    if resource.type == "azurerm_kubernetes_cluster_node_pool":
        return _azure(resource.address, attributes)
    parent = {k: cluster.attributes.get(k) for k in ("location", "node_locations")}
    merged = {k: v for k, v in parent.items() if v is not None} | dict(attributes)
    count = attributes.get("node_count", attributes.get("initial_node_count"))
    return _google(resource.address, merged, count, name=attributes.get("name"))


def _add_pool(cluster: Cluster, resource: Resource) -> None:
    attributes = plain_attributes(resource.attributes)
    if resource.type == "aws_eks_fargate_profile":
        for rule in mappings(attributes.get("selector")):
            if isinstance(rule.get("namespace"), str):
                labels = _labels(rule.get("labels"))
                cluster.fargate.append(FargateRule(rule["namespace"], labels, resource.address))
    else:
        cluster.pools.append(read_pool(resource, cluster))


def find_clusters(resources: Mapping[str, Resource], edges: Iterable[Edge]) -> list[Cluster]:
    """Return the stack's clusters with their pools, in address order.

    A pool belongs to the cluster it refers to, or whose name it gives, or to the only
    cluster of its cloud.
    """
    clusters = {
        a: _cluster(r)
        for a, r in sorted(resources.items())
        if r.type in CLUSTER_TYPES and r.mode == "managed"
    }
    if not clusters:
        return []
    refers: dict[tuple[str, str], str] = {}
    for edge in edges:
        source = resources.get(edge.source)
        if edge.target not in clusters or edge.attribute is None or source is None:
            continue
        if clusters[edge.target].cloud == source.provider:  # a name can be on every cloud
            refers.setdefault((edge.source, edge.attribute), edge.target)
    for address, resource in sorted(resources.items()):
        if resource.type not in _POOL_TYPES or resource.mode != "managed":
            continue
        attribute = _POOL_TYPES[resource.type]
        same = [c for c in clusters.values() if c.cloud == resource.provider]
        found = clusters.get(refers.get((address, attribute), ""))
        if found is None and (given := resource.attributes.get(attribute)) is not None:
            named = [c for c in same if c.name is not None and c.name == given.value]
            found = named[0] if len(named) == 1 else None
        if found is None and len(same) == 1:
            found = same[0]
        if found is not None:
            _add_pool(found, resource)
    for cluster in clusters.values():
        # Pods go to nodes that are there anyway before Karpenter starts one.
        cluster.pools.sort(key=lambda p: (p.rules is not None, -p.weight))
    return list(clusters.values())


def _derived(value: JSONValue, reason: str | None) -> AttrValue:
    source = Source.DERIVED if reason is None else Source.ASSUMED
    return AttrValue(value=value, source=source, reason=reason)


def _in_block(resource: Resource, attribute: str, key: str, value: JSONValue) -> JSONValue:
    """Return a nested block's list with one argument replaced."""
    old = resource.attributes.get(attribute)
    blocks = old.value if old is not None else None
    if isinstance(blocks, list) and blocks and isinstance(blocks[0], dict):
        return [{**blocks[0], key: value}, *blocks[1:]]
    return [{key: value}]


def with_nodes(
    resource: Resource, pool: NodePool, nodes: float, reason: str | None = None
) -> Resource:
    """Return the resource that declares ``pool`` with ``nodes`` nodes in all zones together.

    Args:
        resource: The resource at the pool's address.
        pool: The pool.
        nodes: Nodes on average over the month; it need not be whole.
        reason: Why the number is an assumption, when it is one.
    """
    if resource.type == "aws_eks_node_group":
        name, value = "scaling_config", _in_block(resource, "scaling_config", "desired_size", nodes)
    elif resource.type == "azurerm_kubernetes_cluster":
        name = "default_node_pool"
        value = _in_block(resource, name, "node_count", nodes)
    elif resource.type == "google_container_cluster":
        name, value = "initial_node_count", nodes / pool.zones
    elif resource.type == "google_container_node_pool":
        name, value = "node_count", nodes / pool.zones
    elif resource.type in _GROUP_COUNTS:
        name, value = _GROUP_COUNTS[resource.type], nodes
    else:
        name, value = "node_count", nodes
    old = resource.attributes.get(name)
    if old is not None and old.is_unknown and isinstance(value, list) and _holes(old):
        return resource  # a block with other parts that are not known stays as it is
    attributes = {**resource.attributes, name: _derived(value, reason)}
    if resource.type == "google_container_node_pool":
        attributes.pop("autoscaling", None)  # its smallest size would be priced, not the count
    if pool.rules is not None and isinstance(pool.machine, str):
        attributes["instance_types"] = _derived([pool.machine], PICKED)
    return resource.model_copy(update={"attributes": attributes})


def _holes(old: AttrValue) -> bool:
    return isinstance(old.value, list) and "${" in str(old.value)


def as_autoscaled(pool: NodePool, reason: str) -> NodePool:
    """Return ``pool`` as one that an autoscaler sizes, by assumption."""
    return replace(pool, autoscaled=True, assumed=reason)


def nested(value: object, *path: str) -> object:
    """Read a path through nested blocks, taking the first block of each list."""
    for key in path:
        value = mapping(_first(value)).get(key)
    return value
