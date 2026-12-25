"""What the estimate engine reads from a graph, and its usage inputs and input sources.

The engine depends on :class:`EstimateGraph`, the part of the stack graph it needs, so it
works with the full graph model and with small graphs built in tests. Attribute values for
CEL come from :mod:`stackweight.catalog.activation`, shared with defaults and expansions.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Protocol

from stackweight.models.resource import Resource
from stackweight.models.values import Source, Unknown

__all__ = [
    "EstimateGraph",
    "assumed_keys",
    "input_sources",
    "mark_assumed",
    "usage_activation",
    "with_resources",
]


class EstimateGraph(Protocol):
    """The view of the stack graph that pricing needs."""

    @property
    def resources(self) -> Mapping[str, Resource]:
        """Resources by address."""
        ...

    def zone_of(self, address: str) -> str | None:
        """Return the single zone the resource runs in, or ``None`` when not known."""
        ...

    def zones_of(self, address: str) -> list[str]:
        """Return the known zones of a resource; several for one placed in any of them."""
        ...

    def region_of(self, address: str) -> str | None:
        """Return the resource's region, or ``None`` when not known."""
        ...


class _Replaced:
    """A graph with some of its resources replaced; places stay as they were."""

    def __init__(self, graph: EstimateGraph, replaced: Mapping[str, Resource]) -> None:
        self._graph = graph
        self._resources = {**graph.resources, **replaced}

    @property
    def resources(self) -> Mapping[str, Resource]:
        return self._resources

    def zone_of(self, address: str) -> str | None:
        return self._graph.zone_of(address)

    def zones_of(self, address: str) -> list[str]:
        return self._graph.zones_of(address)

    def region_of(self, address: str) -> str | None:
        return self._graph.region_of(address)


def with_resources(graph: EstimateGraph, replaced: Mapping[str, Resource]) -> EstimateGraph:
    """Return ``graph`` with resources replaced by address; nothing moves."""
    return _Replaced(graph, replaced) if replaced else graph


def usage_activation(
    figures: Mapping[str, float | Unknown], keys: Iterable[str], address: str
) -> dict[str, float | Unknown]:
    """Return the usage figures for one resource, with an ``Unknown`` for each missing key.

    Args:
        figures: The figures given for the resource.
        keys: The usage keys the expressions may read.
        address: The resource address, named in the reason of a missing figure.
    """
    out: dict[str, float | Unknown] = dict(figures)
    for key in keys:
        if key not in out:
            out[key] = Unknown.of(f"usage figure {key} is not set for {address}")
    return out


def assumed_keys(assumed: frozenset[tuple[str, str]], address: str) -> frozenset[str]:
    """Return the usage keys of ``address`` whose derived figure rests on an assumption."""
    return frozenset(key for a, key in assumed if a == address)


def mark_assumed(sources: dict[str, Source], keys: frozenset[str]) -> dict[str, Source]:
    """Mark the usage figures in ``keys`` as assumed in ``sources``."""
    for key in keys:
        if f"usage.{key}" in sources:
            sources[f"usage.{key}"] = Source.ASSUMED
    return sources


def input_sources(references: Iterable[str], resource: Resource) -> dict[str, Source]:
    """Return where each input read by ``references`` came from.

    Args:
        references: Dotted paths read by a component's expressions (``attrs.size``,
            ``usage.requests``, ``region``).
        resource: The resource the component prices.

    Returns:
        Attribute names, ``usage.<key>``, ``region``, ``zone`` and ``subnet_count`` mapped to
        their source.
    """
    out: dict[str, Source] = {}
    for ref in references:
        head, _, rest = ref.partition(".")
        if head == "resource":
            # Hidden rules read the resource as ``resource.attrs``, ``resource.zone`` ...
            head, _, rest = rest.partition(".")
            if head == "type":
                continue
        if head == "attrs" and rest:
            name = rest.split(".", 1)[0]
            for attr, value in resource.attributes.items():
                if attr == name or attr.startswith(name + "."):
                    out[attr] = value.source
        elif head == "usage" and rest:
            out[f"usage.{rest.split('.', 1)[0]}"] = Source.USAGE
        elif head in ("region", "zone"):
            out[head] = getattr(resource.placement, head).source
        elif head == "subnet_count":
            out[head] = resource.placement.subnet_id.source
    return dict(sorted(out.items()))
