"""Edges between Kubernetes objects: who selects, routes to, scales, mounts and calls whom.

Nothing in a manifest is an address, so every link is by name and label within a namespace,
as the cluster itself resolves them: a Service picks pods by label, an Ingress names
Services, an autoscaler names a workload, and an application names the Services it calls by
their DNS names (``cart``, ``cart.shop``, ``cart.shop.svc.cluster.local``) in its settings.
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any, Final

from stackweight.kubernetes.describe import WORKLOAD_TYPES
from stackweight.kubernetes.hosts import host_of
from stackweight.kubernetes.knative import KNATIVE
from stackweight.models.graph import Edge, EdgeKind

__all__ = ["KIND_TYPES", "SCALER_TYPES", "Item", "Names", "link", "service_names"]

KIND_TYPES: Final = {
    "Deployment": "kubernetes_deployment",
    "StatefulSet": "kubernetes_stateful_set",
    "DaemonSet": "kubernetes_daemonset",
    "ReplicaSet": "kubernetes_replica_set",
    "ReplicationController": "kubernetes_replication_controller",
    "Rollout": "kubernetes_rollout",
}
"""Kinds that an autoscaler or a rollout can name."""

SCALER_TYPES: Final = (
    "kubernetes_horizontal_pod_autoscaler",
    "kubernetes_scaled_object",
    "kubernetes_http_scaled_object",
)
"""Objects that change how many pods a workload runs."""


@dataclass(frozen=True, slots=True)
class Item:
    """One object to link: its address, type, namespace, name and plain attributes."""

    address: str
    type: str
    namespace: str
    name: str
    attributes: Mapping[str, Any]


@dataclass(slots=True)
class Names:
    """Objects by what other objects call them."""

    by_name: dict[tuple[str, str, str], str] = field(default_factory=dict)
    by_label: dict[tuple[str, str, str], set[str]] = field(default_factory=dict)

    @classmethod
    def of(cls, items: Iterable[Item]) -> Names:
        """Index ``items`` by type, namespace and name, and pods by label."""
        names = cls()
        for item in items:
            names.by_name[item.type, item.namespace, item.name] = item.address
            if item.type in WORKLOAD_TYPES:
                for key, value in _dict(item.attributes.get("pod_labels")).items():
                    names.by_label.setdefault((item.namespace, key, str(value)), set()).add(
                        item.address
                    )
        return names

    def named(self, type_: str, namespace: str, name: object) -> str | None:
        """Return the address of an object by type, namespace and name."""
        return self.by_name.get((type_, namespace, name)) if isinstance(name, str) else None

    def selected(self, namespace: str, selector: Mapping[str, Any]) -> list[str]:
        """Return the workloads whose pods carry every label of ``selector``."""
        found: set[str] | None = None
        for key, value in selector.items():
            having = self.by_label.get((namespace, key, str(value)), set())
            found = set(having) if found is None else found & having
            if not found:
                return []
        return sorted(found or ())

    def service(self, host: str, namespace: str) -> str | None:
        """Return the Service a host name reaches from ``namespace``, if it is in the stack."""
        parts = host.removesuffix(".cluster.local").removesuffix(".svc").split(".")
        if len(parts) <= 2:
            space = parts[1] if len(parts) == 2 else namespace
            return self.named("kubernetes_service", space, parts[0]) or self.named(
                KNATIVE, space, parts[0]
            )
        if len(parts) == 3:  # one pod behind a headless Service
            return self.named("kubernetes_service", parts[2], parts[1])
        return None


def service_names(namespace: str, name: str) -> tuple[str, ...]:
    """Return the names a Service answers to that also look like public host names."""
    return (
        name,
        f"{name}.{namespace}",
        f"{name}.{namespace}.svc",
        f"{name}.{namespace}.svc.cluster.local",
    )


def _dict(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _dicts(value: object) -> list[Mapping[str, Any]]:
    return [v for v in value if isinstance(v, Mapping)] if isinstance(value, list) else []


type _Link = tuple[str, str, EdgeKind, str]


def _workload_links(item: Item, names: Names) -> Iterator[_Link]:
    attributes, space = item.attributes, item.namespace
    for attribute, type_ in (
        ("claims", "kubernetes_persistent_volume_claim"),
        ("config_maps", "kubernetes_config_map"),
        ("secrets", "kubernetes_secret"),
    ):
        for name in attributes.get(attribute) or []:
            if (target := names.named(type_, space, name)) is not None:
                yield item.address, target, EdgeKind.REFERENCE, attribute
    account = names.named("kubernetes_service_account", space, attributes.get("service_account"))
    if account is not None:
        yield item.address, account, EdgeKind.REFERENCE, "service_account"
    headless = names.named("kubernetes_service", space, attributes.get("service_name"))
    if headless is not None:
        yield item.address, headless, EdgeKind.REFERENCE, "service_name"
    reference = names.named("kubernetes_deployment", space, attributes.get("workload_ref"))
    if reference is not None:
        yield item.address, reference, EdgeKind.REFERENCE, "workload_ref"


def _calls(item: Item, callers: Iterable[str], names: Names) -> Iterator[_Link]:
    for entry in _dicts(item.attributes.get("connections")):
        target = names.service(host_of(str(entry.get("value"))), item.namespace)
        if target is None:
            continue
        for caller in callers:
            yield caller, target, EdgeKind.DATA_FLOW, "settings"


def _links(item: Item, names: Names, users: Mapping[str, list[str]]) -> Iterator[_Link]:
    attributes, space = item.attributes, item.namespace
    if item.type in WORKLOAD_TYPES:
        yield from _workload_links(item, names)
        yield from _calls(item, [item.address], names)
    elif item.type == "kubernetes_config_map":
        yield from _calls(item, users.get(item.address, ()), names)
    elif item.type == "kubernetes_service":
        for target in names.selected(space, _dict(attributes.get("selector"))):
            yield item.address, target, EdgeKind.NETWORK, "selector"
        outside = attributes.get("external_name")
        if isinstance(outside, str) and (found := names.service(outside, space)) is not None:
            yield item.address, found, EdgeKind.NETWORK, "external_name"
    elif item.type in ("kubernetes_ingress", "kubernetes_http_route"):
        for rule in _dicts(attributes.get("rules")):
            where = str(rule.get("namespace") or space)
            found = names.named("kubernetes_service", where, rule.get("service"))
            if found is not None:
                yield item.address, found, EdgeKind.NETWORK, "rules"
        for parent in _dicts(attributes.get("parents")):
            where = str(parent.get("namespace") or space)
            found = names.named("kubernetes_gateway", where, parent.get("name"))
            if found is not None:
                yield found, item.address, EdgeKind.NETWORK, "routes"
        found = names.named("kubernetes_ingress_class", "", attributes.get("ingress_class"))
        if found is not None:
            yield item.address, found, EdgeKind.REFERENCE, "ingress_class"
    elif item.type == "kubernetes_gateway":
        found = names.named("kubernetes_gateway_class", "", attributes.get("gateway_class"))
        if found is not None:
            yield item.address, found, EdgeKind.REFERENCE, "gateway_class"
    elif item.type in SCALER_TYPES or item.type == "kubernetes_vertical_pod_autoscaler":
        kind = KIND_TYPES.get(str(attributes.get("target_kind")))
        found = names.named(kind, space, attributes.get("target")) if kind else None
        if found is not None:
            yield item.address, found, EdgeKind.REFERENCE, "target"
    elif item.type == "kubernetes_pod_disruption_budget":
        for target in names.selected(space, _dict(attributes.get("selector"))):
            yield item.address, target, EdgeKind.REFERENCE, "selector"
    elif item.type == "kubernetes_persistent_volume_claim":
        for type_, attribute in (
            ("kubernetes_storage_class", "storage_class"),
            ("kubernetes_persistent_volume", "volume_name"),
        ):
            found = names.named(type_, "", attributes.get(attribute))
            if found is not None:
                yield item.address, found, EdgeKind.REFERENCE, attribute


def link(items: Iterable[Item]) -> list[Edge]:
    """Return every edge between ``items``, sorted, each once."""
    listed = list(items)
    names = Names.of(listed)
    users: dict[str, list[str]] = {}
    for item in listed:
        for name in item.attributes.get("config_maps") or [] if item.type in WORKLOAD_TYPES else []:
            found = names.named("kubernetes_config_map", item.namespace, name)
            if found is not None:
                users.setdefault(found, []).append(item.address)
    found_links = {
        made for item in listed for made in _links(item, names, users) if made[0] != made[1]
    }
    return [
        Edge(source=source, target=target, kind=kind, attribute=attribute)
        for source, target, kind, attribute in sorted(found_links)
    ]
