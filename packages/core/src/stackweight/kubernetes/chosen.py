"""The cluster a person describes, for objects whose cluster the stack does not declare.

A ``kubernetes_cluster`` choice says which service runs it and what its nodes are. From that come
the resources a stack would have declared for it: a control plane and a node pool of EKS, AKS or
GKE, or machines of the person's own. They are priced like any other resource.

A self-managed cluster has no control plane fee. Its control plane is one more machine to pay
for, or three when it has to survive the loss of one
(https://kubernetes.io/docs/setup/production-environment/tools/kubeadm/high-availability/).
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Final

from stackweight.catalog.activation import plain_value
from stackweight.kubernetes.machine_groups import self_managed_clusters
from stackweight.kubernetes.pools import (
    CLUSTER_TYPES,
    NODE_ROLE,
    OWN_NODES,
    Cluster,
    find_clusters,
)
from stackweight.kubernetes.services import (
    CLOUD_OF,
    OWN_HARDWARE,
    SELF_MANAGED,
    SERVICE_NAMES,
    managed_service,
)
from stackweight.models.resource import Placement, Resource
from stackweight.models.values import AttrValue, JSONValue, Source, Unknown
from stackweight.providers import GLOBAL_REGION

__all__ = ["Description", "cluster_of", "describe_choice", "pool_for", "resources_of"]

_POD_BILLED: Final = {"eks": "fargate", "gke": "autopilot"}
_NODE_DISK_GIB: Final = 20
_DISK_WHY: Final = "the disk of a node is not given; 20 GB of SSD is assumed, as on EKS"
_GROUP_TYPES: Final = {
    "aws": ("aws_autoscaling_group", "instance_type", "desired_capacity"),
    "azure": ("azurerm_linux_virtual_machine_scale_set", "sku", "instances"),
    "gcp": ("google_compute_instance_group_manager", "machine_type", "target_size"),
}
"""A group of machines on each cloud, with where its machine type and its size are."""


@dataclass(frozen=True, slots=True)
class Description:
    """What a choice says.

    Attributes:
        choice: The ``kubernetes_cluster`` resource.
        service: The service that runs the cluster.
        cloud: The cloud its machines are on, or :data:`OWN_HARDWARE`.
        region: The region.
        node_type: The machine type; ``None`` when Karpenter picks it, or on own hardware.
        nodes: A fixed number of nodes.
        low: Fewest nodes an autoscaler keeps.
        high: Most nodes it starts.
        control_planes: Machines that run a self-managed control plane.
    """

    choice: Resource
    service: str
    cloud: str
    region: AttrValue
    node_type: str | None
    nodes: float | None
    low: float | None
    high: float | None
    control_planes: float | None

    @property
    def fewest(self) -> float:
        """Nodes that run whatever the pods need."""
        if self.nodes is not None:
            return self.nodes
        return self.low if self.low is not None else 1

    @property
    def is_per_pod(self) -> bool:
        """Whether pods are billed and there are no nodes."""
        return (self.node_type or "").lower() == _POD_BILLED.get(self.service)


def _value(resource: Resource, name: str) -> Any:  # noqa: ANN401
    found = resource.attributes.get(name)
    return plain_value(found) if found is not None else None


def _amount(resource: Resource, name: str) -> float | None:
    value = _value(resource, name)
    known = isinstance(value, int | float) and not isinstance(value, bool)
    return float(value) if known else None


def _missing(name: str, value: object) -> str:
    if isinstance(value, Unknown):
        return value.reason_text()
    return f"the cluster's {name} is not set"


def place_of(choice: Resource) -> tuple[str, str] | str:
    """Return the service and cloud of a choice, or why they are not known."""
    service, cloud = _value(choice, "service"), _value(choice, "cloud")
    if isinstance(service, str) and service not in SERVICE_NAMES:
        return f"{service} is not one of eks, aks, gke and self-managed"
    if isinstance(service, str) and service in CLOUD_OF:
        return service, CLOUD_OF[service]
    if not isinstance(cloud, str) or not cloud:
        return _missing("cloud", cloud)
    if cloud == OWN_HARDWARE:
        return SELF_MANAGED, cloud
    if cloud not in CLUSTER_TYPES.values():
        return f"{cloud} is not a cloud whose clusters can be priced"
    return (SELF_MANAGED if service == SELF_MANAGED else managed_service(cloud)), cloud


def describe_choice(choice: Resource, *, picks_nodes: bool) -> Description | str:
    """Read a choice, or say what is still missing.

    Args:
        choice: The ``kubernetes_cluster`` resource.
        picks_nodes: Whether a Karpenter NodePool among the objects picks the machines.
    """
    place = place_of(choice)
    if isinstance(place, str):
        return place
    service, cloud = place
    region = choice.attributes.get("region")
    node_type = _value(choice, "node_type")
    if cloud == OWN_HARDWARE:
        region = AttrValue(value=GLOBAL_REGION, source=Source.DEFAULT)
        for name in ("node_cpu", "node_memory_gib"):
            if not _amount(choice, name):
                return _missing(name, _value(choice, name))
    elif region is None or not isinstance(region.value, str) or not region.value:
        return _missing("region", _value(choice, "region"))
    elif not isinstance(node_type, str) or not node_type:
        if not (picks_nodes and node_type is None and service == "eks"):
            return _missing("node_type", node_type)
    elif node_type.lower() in _POD_BILLED.values() and (
        node_type.lower() != _POD_BILLED.get(service)
    ):
        return f"{SERVICE_NAMES[service]} has no {node_type}; name the machine type of its nodes"
    return Description(
        choice=choice,
        service=service,
        cloud=cloud,
        region=region,
        node_type=node_type if isinstance(node_type, str) else None,
        nodes=_amount(choice, "nodes"),
        low=_amount(choice, "min_nodes"),
        high=_amount(choice, "max_nodes"),
        control_planes=_amount(choice, "control_planes"),
    )


def _made(
    given: Description, suffix: str, type_: str, attributes: dict[str, JSONValue | AttrValue]
) -> Resource:
    provider = "kubernetes" if given.cloud == OWN_HARDWARE else given.cloud
    return Resource(
        address=f"{given.choice.address}#{suffix}",
        provider=provider,  # type: ignore[arg-type]
        type=type_,
        name=f"cluster#{suffix}",
        attributes={
            k: v if isinstance(v, AttrValue) else AttrValue(value=v, source=Source.OVERRIDE)
            for k, v in attributes.items()
        },
        placement=Placement(region=given.region),
        derived_from=given.choice.address,
    )


def _eks_nodes(given: Description, name: str) -> Resource:
    scaling: dict[str, JSONValue] = {"desired_size": given.fewest}
    if given.nodes is None:
        scaling |= {"min_size": given.fewest, "max_size": given.high}
    return _made(
        given,
        "nodes",
        "aws_eks_node_group",
        {
            "cluster_name": name,
            "instance_types": [given.node_type],
            "scaling_config": [scaling],
            "sized_by_pods": given.nodes is None,
        },
    )


def _aks_block(given: Description) -> dict[str, JSONValue]:
    block: dict[str, JSONValue] = {"name": "nodes", "vm_size": given.node_type}
    block["node_count"] = given.fewest
    if given.nodes is None:
        block |= {"auto_scaling_enabled": True, "min_count": given.fewest, "max_count": given.high}
    return block


def _gke_nodes(given: Description, name: str) -> Resource:
    place = given.region.value if isinstance(given.region.value, str) else None
    pool: dict[str, JSONValue | AttrValue] = {
        "cluster": name,
        "location": place,
        "node_config": [{"machine_type": given.node_type}],
        "node_count": given.fewest / 3,  # GKE counts nodes in each of a region's three zones
    }
    if given.nodes is None:
        limits: dict[str, JSONValue] = {"total_min_node_count": given.fewest}
        if given.high is not None:
            limits["total_max_node_count"] = given.high
        pool["autoscaling"] = [limits]
    return _made(given, "nodes", "google_container_node_pool", pool)


def _own_machines(given: Description, suffix: str, count: float, *, sized: bool) -> Resource:
    """Return a group of the person's own machines, on a cloud or on hardware of their own."""
    role: JSONValue = "control-plane" if suffix == "control_plane" else "worker"
    if given.cloud == OWN_HARDWARE:
        copied: dict[str, JSONValue | AttrValue] = {
            name: given.choice.attributes[name]
            for name in ("node_cpu", "node_memory_gib", "node_monthly_usd")
            if name in given.choice.attributes
        }
        copied.setdefault(
            "node_monthly_usd",
            AttrValue.unknown("say what one of your machines costs a month: node_monthly_usd"),
        )
        copied |= {"node_count": count, "sized_by_pods": sized, NODE_ROLE: role}
        return _made(given, suffix, OWN_NODES, copied)
    type_, machine, size = _GROUP_TYPES[given.cloud]
    attributes: dict[str, JSONValue | AttrValue] = {machine: given.node_type, size: count}
    attributes |= {"sized_by_pods": sized, NODE_ROLE: role}
    disk = AttrValue(value=_NODE_DISK_GIB, source=Source.ASSUMED, reason=_DISK_WHY)
    if given.cloud == "aws":
        attributes |= {"root_volume_size": disk, "root_volume_type": "gp3"}
        if sized and (given.low is not None or given.high is not None):
            attributes |= {"min_size": given.fewest, "max_size": given.high}
    elif given.cloud == "azure":
        disks: list[JSONValue] = [
            {"storage_account_type": "StandardSSD_LRS", "disk_size_gb": _NODE_DISK_GIB}
        ]
        attributes["os_disk"] = AttrValue(value=disks, source=Source.ASSUMED, reason=_DISK_WHY)
    elif given.cloud == "gcp":
        block: list[JSONValue] = [
            {"boot": True, "disk_size_gb": _NODE_DISK_GIB, "disk_type": "pd-balanced"}
        ]
        attributes["disk"] = AttrValue(value=block, source=Source.ASSUMED, reason=_DISK_WHY)
    return _made(given, suffix, type_, attributes)


def resources_of(given: Description) -> list[Resource]:
    """Return the cluster and the nodes a choice stands for, the cluster first."""
    if given.service == SELF_MANAGED:
        lead = given.control_planes if given.control_planes is not None else 1
        found = [_own_machines(given, "nodes", given.fewest, sized=given.nodes is None)]
        if lead > 0:
            found.insert(0, _own_machines(given, "control_plane", lead, sized=False))
        return found
    if given.service == "eks":
        out = [_made(given, "control_plane", "aws_eks_cluster", {"name": "cluster"})]
        if given.node_type is not None and not given.is_per_pod:
            out.append(_eks_nodes(given, "cluster"))
        return out
    if given.service == "aks":
        pool: dict[str, JSONValue | AttrValue] = {"default_node_pool": [_aks_block(given)]}
        return [_made(given, "nodes", "azurerm_kubernetes_cluster", pool)]
    place = given.region.value if isinstance(given.region.value, str) else None
    head: dict[str, JSONValue | AttrValue] = {"name": "cluster", "location": place}
    if given.is_per_pod:
        return [
            _made(
                given,
                "control_plane",
                "google_container_cluster",
                {**head, "enable_autopilot": True},
            )
        ]
    head |= {"enable_autopilot": False, "remove_default_node_pool": True}
    return [
        _made(given, "control_plane", "google_container_cluster", head),
        _gke_nodes(given, "cluster"),
    ]


def cluster_of(given: Description, made: list[Resource]) -> Cluster:
    """Return the cluster that ``made``, with the catalog's defaults filled in, is."""
    if given.service != SELF_MANAGED:
        cluster = find_clusters({r.address: r for r in made}, [])[0]
        cluster.pods_only = cluster.pods_only or given.is_per_pod
        return cluster
    return self_managed_clusters({r.address: r for r in made}, [])[0]


def pool_for(given: Description, cluster: Cluster) -> Resource:
    """Return the nodes a choice gives to a cluster of the stack that declares none."""
    name = cluster.name or cluster.address
    if given.service == "eks":
        return _eks_nodes(given, name)
    if given.service == "gke":
        return _gke_nodes(given, name)
    block: dict[str, JSONValue | AttrValue] = {**_aks_block(given)}
    block["kubernetes_cluster_id"] = cluster.address
    return _made(given, "nodes", "azurerm_kubernetes_cluster_node_pool", block)
