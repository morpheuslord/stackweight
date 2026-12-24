"""Put the services a definition names into the graph, next to the stack's own resources.

A service becomes a resource at ``service.<name>``, so relations, prices, limits and the
diagram treat it like any other. One that names a ``host`` the application's settings already
name takes that node's place and its edges.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Final

from stackweight.catalog import Catalog
from stackweight.catalog.defaults import apply_defaults
from stackweight.graph.build import StackGraph
from stackweight.graph.outside import (
    DECLARED_PRICE,
    OUTSIDE_PREFIX,
    known_service,
    outside_resource,
)
from stackweight.graph.platforms import complete_platform
from stackweight.load.services_schema import SERVICE_PREFIX, ServiceDef
from stackweight.models.resource import Placement, Resource
from stackweight.models.values import AttrValue, JSONValue, Source
from stackweight.providers import GLOBAL_REGION, PLATFORMS, canonical_type, provider_of_type

__all__ = ["DECLARED_LIMITS", "service_address", "with_services"]

DECLARED_LIMITS: Final = "declared_limits"
"""The attribute that holds limits written in the definitions."""


def service_address(name: str, service: ServiceDef) -> str:
    """Return the address a service has in the graph."""
    return service.resource if service.resource is not None else SERVICE_PREFIX + name


def _given(value: JSONValue) -> AttrValue:
    return AttrValue(value=value, source=Source.OVERRIDE)


def _terms(service: ServiceDef) -> dict[str, AttrValue]:
    """Return the price and limits as attributes the cost model and the load engine read."""
    out: dict[str, AttrValue] = {}
    if service.price is not None:
        amounts: dict[str, JSONValue] = dict(service.price.amounts())
        out[DECLARED_PRICE] = _given(amounts)
        out["declared_included"] = _given(service.price.included.model_dump(mode="json"))
    if service.limits:
        out[DECLARED_LIMITS] = _given({d.value: v for d, v in service.limits.items()})
    return out


def _region(service: ServiceDef, *, regional: bool) -> AttrValue:
    if service.region is not None:
        return _given(service.region)
    if regional:
        return AttrValue.unknown("the definitions do not say which region the service runs in")
    return AttrValue(value=GLOBAL_REGION, source=Source.DEFAULT)


def _resource(name: str, service: ServiceDef, catalog: Catalog) -> Resource:
    address = SERVICE_PREFIX + name
    if service.type is not None:
        provider = provider_of_type(service.type)
        if provider is None:
            msg = f"services.{name}.type: no platform has resources of type {service.type}"
            raise ValueError(msg)
        resource = Resource(
            address=address,
            provider=provider,
            type=canonical_type(service.type),
            name=service.label or name,
            attributes={k: _given(v) for k, v in service.attributes.items()} | _terms(service),
            placement=Placement(region=_region(service, regional=PLATFORMS[provider].regional)),
        )
        return complete_platform(apply_defaults(resource, catalog))
    host = service.host or name
    known = known_service(host)
    found = outside_resource(
        host,
        service.kind or "other",
        label=service.label or (known[0] if known else None),
        address=address,
    )
    extra = _terms(service)
    if service.cloud is not None:
        extra["cloud"] = _given(service.cloud)
    kept = {k: v for k, v in found.attributes.items() if k != "host" or service.host is not None}
    return found.model_copy(
        update={
            "name": service.label or name,
            "attributes": kept | extra,
            "placement": Placement(region=_region(service, regional=False)),
        }
    )


def with_services(
    graph: StackGraph, services: Mapping[str, ServiceDef], catalog: Catalog
) -> StackGraph:
    """Return ``graph`` with the services added; the graph given is not changed.

    Args:
        graph: The stack's graph.
        services: The definition's services by name.
        catalog: Supplies defaults for services that are resources of the catalog.

    Raises:
        ValueError: When a service's ``type`` belongs to no platform.
    """
    if not services:
        return graph
    resources = dict(graph.resources)
    moved: dict[str, str] = {}
    for name, service in services.items():
        if service.resource is not None:
            target = resources.get(service.resource)
            if target is not None:
                merged = {**target.attributes, **_terms(service)}
                resources[target.address] = target.model_copy(update={"attributes": merged})
            continue
        resource = _resource(name, service, catalog)
        resources[resource.address] = resource
        if service.host is not None:
            old = OUTSIDE_PREFIX + service.host.lower()
            if resources.pop(old, None) is not None:
                moved[old] = resource.address
    edges = [
        e
        if e.target not in moved
        else e.model_copy(update={"target": moved[e.target], "attribute": "settings"})
        for e in graph.edges
    ]
    return graph.model_copy(
        update={"resources": {a: resources[a] for a in sorted(resources)}, "edges": edges}
    )
