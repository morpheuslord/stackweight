"""Machines that people run Kubernetes on themselves, found in a stack by their start scripts.

Nothing in a stack declares a cluster that is installed with kubeadm, k3s or RKE2. Its machines
are plain virtual machines whose first start runs the installer, so their start script shows
which of them is a control plane and which only runs pods:

- kubeadm: ``kubeadm init`` and ``kubeadm join``
  (https://kubernetes.io/docs/setup/production-environment/tools/kubeadm/create-cluster-kubeadm/).
  A control plane takes no other pods, by its taint;
- k3s: a server, or an agent that is given ``K3S_URL`` (https://docs.k3s.io/quick-start).
  Servers run pods too;
- RKE2: ``rke2-server`` and ``rke2-agent`` (https://docs.rke2.io/install/quickstart);
- MicroK8s: every machine runs pods (https://microk8s.io/docs/clustering).

The script is only read, never run.
"""

from __future__ import annotations

import base64
import binascii
import re
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass
from typing import Final

from stackweight.catalog.activation import plain_attributes
from stackweight.kubernetes.pools import (
    CONTROL_PLANE_TAINT,
    NODE_ROLE,
    OWN_NODES,
    Cluster,
    NodePool,
    find_clusters,
    known_list,
    own_pool,
)
from stackweight.models.graph import Edge
from stackweight.models.resource import Resource
from stackweight.models.values import AttrValue, JSONValue, Unknown

__all__ = ["MACHINE_TYPES", "clusters_in", "machine_pool", "self_managed_clusters"]


@dataclass(frozen=True, slots=True)
class _Machines:
    """How a type of machine, or of a group of them, says what it is."""

    cloud: str
    machine: str
    count: str | None = None
    low: str | None = None
    high: str | None = None


MACHINE_TYPES: Final[Mapping[str, _Machines]] = {
    "aws_instance": _Machines("aws", "instance_type"),
    "aws_autoscaling_group": _Machines(
        "aws", "instance_type", "desired_capacity", "min_size", "max_size"
    ),
    "azurerm_linux_virtual_machine": _Machines("azure", "size"),
    "azurerm_linux_virtual_machine_scale_set": _Machines("azure", "sku", "instances"),
    "google_compute_instance": _Machines("gcp", "machine_type"),
    "google_compute_instance_group_manager": _Machines("gcp", "machine_type", "target_size"),
    "google_compute_region_instance_group_manager": _Machines("gcp", "machine_type", "target_size"),
}
"""Types that can be the nodes of a cluster that people manage themselves."""
_TEMPLATES: Final = frozenset(
    {
        "aws_launch_template",
        "aws_launch_configuration",
        "google_compute_instance_template",
        "google_compute_region_instance_template",
    }
)
_SCRIPTS: Final = ("user_data", "user_data_base64", "custom_data", "metadata_startup_script")
_MAX_SCRIPT: Final = 262_144
_BASE64: Final = re.compile(r"[A-Za-z0-9+/\s]{24,}={0,2}\s*")

_KUBEADM: Final = re.compile(r"\bkubeadm\s+(init|join)\b([^\n]*(?:\\\n[^\n]*)*)")
_K3S: Final = re.compile(r"get\.k3s\.io|\bk3s\s+(?:server|agent)\b|\bINSTALL_K3S_")
_K3S_AGENT: Final = re.compile(r"\bK3S_URL=|\bk3s\s+agent\b|INSTALL_K3S_EXEC=[\"']?agent\b")
_RKE2: Final = re.compile(r"get\.rke2\.io|\brke2-(?:server|agent)\b|\bINSTALL_RKE2_")
_RKE2_AGENT: Final = re.compile(r"\brke2-agent\b|INSTALL_RKE2_TYPE=[\"']?agent\b")
_MICROK8S: Final = re.compile(
    r"\bsnap\s+install\s+microk8s\b|\bmicrok8s\s+(?:join|status|enable)\b"
)


@dataclass(frozen=True, slots=True)
class _Role:
    """What a start script installs."""

    distribution: str
    control_plane: bool


def _decoded(text: str) -> str:
    """Return a script; clouds take them as base64."""
    if not _BASE64.fullmatch(text):
        return text
    try:
        return base64.b64decode("".join(text.split()), validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return text


def _role(script: str) -> _Role | None:
    text = _decoded(script[:_MAX_SCRIPT])
    kubeadm = _KUBEADM.findall(text)
    if kubeadm:
        leads = any(word == "init" or "--control-plane" in rest for word, rest in kubeadm)
        return _Role("kubeadm", leads)
    if _RKE2.search(text):
        return _Role("rke2", _RKE2_AGENT.search(text) is None)
    if _K3S.search(text):
        return _Role("k3s", _K3S_AGENT.search(text) is None)
    return _Role("microk8s", True) if _MICROK8S.search(text) else None


def _scripts(resource: Resource) -> Iterator[str]:
    for name in _SCRIPTS:
        found = resource.attributes.get(name)
        if found is not None and isinstance(found.value, str):
            yield found.value
    metadata = resource.attributes.get("metadata")
    kept = metadata.value if metadata is not None else None
    if isinstance(kept, dict):
        script = kept.get("startup-script")
        if isinstance(script, str):
            yield script


def _whole(value: object) -> int | None:
    known = isinstance(value, int | float) and not isinstance(value, bool)
    return max(0, int(value)) if known else None  # type: ignore[call-overload]


def machine_pool(
    resource: Resource, *, control_plane: bool = False, tainted: bool = False
) -> NodePool:
    """Return machines as the nodes of a cluster.

    Args:
        resource: The machine, or the group of machines.
        control_plane: Whether they run the control plane.
        tainted: Whether they take no pods that do not ask for a control plane.
    """
    kind = MACHINE_TYPES[resource.type]
    attributes = plain_attributes(resource.attributes)
    machine = attributes.get(kind.machine)
    count: float | Unknown | None = 1.0
    if kind.count is not None:
        given = attributes.get(kind.count, attributes.get(kind.low or ""))
        known = _whole(given)
        count = given if isinstance(given, Unknown) else float(known if known is not None else 1)
    zones = tuple(known_list(resource.placement.zone))
    label = "node-role.kubernetes.io/control-plane"
    return NodePool(
        address=resource.address,
        cloud=kind.cloud,
        machine=machine if isinstance(machine, str | Unknown) else Unknown.of("no machine type"),
        count=count,
        low=_whole(attributes.get(kind.low)) if kind.low else None,
        high=_whole(attributes.get(kind.high)) if kind.high else None,
        autoscaled=attributes.get("sized_by_pods") is True,
        zones=len(zones) or 1,
        zone_names=zones,
        labels={label: ""} if control_plane else {},
        taints=(CONTROL_PLANE_TAINT,) if tainted else (),
        self_managed=True,
    )


def _templates(resources: Mapping[str, Resource], edges: Iterable[Edge]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    for edge in edges:
        target = resources.get(edge.target)
        if target is not None and target.type in _TEMPLATES:
            out.setdefault(edge.source, []).append(edge.target)
    return out


def _region(value: AttrValue) -> JSONValue:
    return value.value if isinstance(value.value, str) else None


def _described(resources: Iterable[Resource]) -> list[Cluster]:
    """Return the clusters whose machines a person described, by the choice that made them."""
    groups: dict[str, list[Resource]] = {}
    for resource in sorted(resources, key=lambda r: r.address):
        if NODE_ROLE in resource.attributes and resource.derived_from is not None:
            groups.setdefault(resource.derived_from, []).append(resource)
    out: list[Cluster] = []
    for _, members in sorted(groups.items()):
        pools = []
        for resource in members:
            lead = resource.attributes[NODE_ROLE].value == "control-plane"
            read = own_pool if resource.type == OWN_NODES else machine_pool
            pools.append(read(resource, control_plane=lead, tainted=lead))
        cloud = pools[0].cloud
        out.append(Cluster(members[0].address, cloud, None, {}, pools, service="self-managed"))
    return out


def self_managed_clusters(
    resources: Mapping[str, Resource], edges: Iterable[Edge]
) -> list[Cluster]:
    """Return the clusters whose machines install Kubernetes when they start.

    Machines of one cloud and region belong to one cluster, since nothing else in a stack
    says which control plane a machine joins.
    """
    machines = [r for r in resources.values() if r.type in MACHINE_TYPES and r.mode == "managed"]
    described = _described(resources.values())
    if not machines:
        return described
    templates = _templates(resources, edges)
    groups: dict[tuple[str, str], list[tuple[Resource, _Role]]] = {}
    for resource in sorted(machines, key=lambda r: r.address):
        if resource.derived_from is not None:
            continue
        sources = [resource, *(resources[t] for t in templates.get(resource.address, ()))]
        roles = (_role(script) for source in sources for script in _scripts(source))
        role = next((r for r in roles if r is not None), None)
        if role is not None:
            key = (MACHINE_TYPES[resource.type].cloud, str(_region(resource.placement.region)))
            groups.setdefault(key, []).append((resource, role))
    out = described
    for (cloud, _), members in sorted(groups.items()):
        lead = next((r for r, role in members if role.control_plane), members[0][0])
        distribution = next(role.distribution for r, role in members if r is lead)
        cluster = Cluster(
            lead.address, cloud, None, {}, service="self-managed", distribution=distribution
        )
        cluster.pools = [
            machine_pool(
                resource,
                control_plane=role.control_plane,
                tainted=role.control_plane and role.distribution == "kubeadm",
            )
            for resource, role in members
        ]
        out.append(cluster)
    return out


def clusters_in(resources: Mapping[str, Resource], edges: Iterable[Edge]) -> list[Cluster]:
    """Return every cluster of a stack: the managed ones, then the ones people run."""
    listed = list(edges)
    return [*find_clusters(resources, listed), *self_managed_clusters(resources, listed)]
