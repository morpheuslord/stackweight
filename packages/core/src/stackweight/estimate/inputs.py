"""What the estimate engine reads from a graph, and its usage inputs and input sources.

The engine depends on :class:`EstimateGraph`, the part of the stack graph it needs, so it
works with the full graph model and with small graphs built in tests. Attribute values for
CEL come from :mod:`stackweight.catalog.activation`, shared with defaults and expansions.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from functools import cached_property, lru_cache
from typing import Any, Protocol

from stackweight.catalog.activation import plain_attributes, subnet_count
from stackweight.models.left_out import LeftOut
from stackweight.models.resource import Resource
from stackweight.models.values import Source, Unknown

__all__ = [
    "EstimateGraph",
    "ResourceFacts",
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

    @property
    def left_out(self) -> Sequence[LeftOut]:
        """What the code asks for that is no resource here."""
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

    @property
    def left_out(self) -> Sequence[LeftOut]:
        return self._graph.left_out

    def zone_of(self, address: str) -> str | None:
        return self._graph.zone_of(address)

    def zones_of(self, address: str) -> list[str]:
        return self._graph.zones_of(address)

    def region_of(self, address: str) -> str | None:
        return self._graph.region_of(address)


def with_resources(graph: EstimateGraph, replaced: Mapping[str, Resource]) -> EstimateGraph:
    """Return ``graph`` with resources replaced by address; nothing moves."""
    return _Replaced(graph, replaced) if replaced else graph


class ResourceFacts:
    """What expressions read of one resource, worked out once for all its rules.

    Args:
        resource: The resource; it may differ from the graph's copy at its address.
        graph: The graph that says where it sits.
    """

    def __init__(self, resource: Resource, graph: EstimateGraph) -> None:
        """Read the resource's attributes and place."""
        self.resource = resource
        self.attrs: dict[str, Any] = plain_attributes(resource.attributes)
        self.region = graph.region_of(resource.address)
        self.zone = graph.zone_of(resource.address)
        self.subnet_count = subnet_count(resource)

    @cached_property
    def attribute_sources(self) -> dict[str, tuple[tuple[str, Source], ...]]:
        """The source of each attribute, dotted defaults listed under their block's name."""
        out: dict[str, tuple[tuple[str, Source], ...]] = {}
        for name, value in self.resource.attributes.items():
            root = name.split(".", 1)[0]
            out[root] = (*out.get(root, ()), (name, value.source))
        return out

    def shape(self, attributes: Iterable[str]) -> tuple[object, ...]:
        """Return all that expressions that read only ``attributes`` can tell of the resource.

        Text stays as it is and other values become their ``repr`` in a tuple, which keeps
        ``1``, ``True`` and ``"1"`` apart.
        """
        resource, place = self.resource, self.resource.placement
        out: list[object] = [resource.provider, resource.type, self.region, self.zone]
        out += [repr(self.subnet_count), place.subnet_id.source]
        for known, value in ((self.region, place.region), (self.zone, place.zone)):
            out.append(value.source)
            if known is None:
                out.append((repr(value.value), value.reason))
        for name in attributes:
            if name in self.attrs:
                value = self.attrs[name]
                out.append(value if isinstance(value, str) else (repr(value),))
            else:
                out.append(None)
            out.append(self.attribute_sources.get(name, ()))
        return tuple(out)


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


def assumed_keys(assumed: Iterable[tuple[str, str]]) -> dict[str, frozenset[str]]:
    """Return the usage keys whose derived figure rests on an assumption, by address."""
    out: dict[str, set[str]] = {}
    for address, key in assumed:
        out.setdefault(address, set()).add(key)
    return {address: frozenset(keys) for address, keys in out.items()}


def mark_assumed(sources: dict[str, Source], keys: frozenset[str]) -> dict[str, Source]:
    """Mark the usage figures in ``keys`` as assumed in ``sources``."""
    for key in keys:
        if f"usage.{key}" in sources:
            sources[f"usage.{key}"] = Source.ASSUMED
    return sources


@lru_cache(maxsize=4096)
def _inputs_named(references: frozenset[str]) -> tuple[tuple[str, str], ...]:
    """Return the kind and name of every input ``references`` read."""
    out: list[tuple[str, str]] = []
    for ref in references:
        head, _, rest = ref.partition(".")
        if head == "resource":
            # Hidden rules read the resource as ``resource.attrs``, ``resource.zone`` ...
            head, _, rest = rest.partition(".")
        if head in ("attrs", "usage"):
            if rest:
                out.append((head, rest.split(".", 1)[0]))
        elif head in ("region", "zone", "subnet_count"):
            out.append((head, head))
    return tuple(sorted(set(out)))


def input_sources(references: Iterable[str], facts: ResourceFacts) -> dict[str, Source]:
    """Return where each input read by ``references`` came from.

    Args:
        references: Dotted paths read by a component's expressions (``attrs.size``,
            ``usage.requests``, ``region``).
        facts: The resource the component prices.

    Returns:
        Attribute names, ``usage.<key>``, ``region``, ``zone`` and ``subnet_count`` mapped to
        their source.
    """
    out: dict[str, Source] = {}
    placement = facts.resource.placement
    for kind, name in _inputs_named(frozenset(references)):
        if kind == "attrs":
            out.update(facts.attribute_sources.get(name, ()))
        elif kind == "usage":
            out[f"usage.{name}"] = Source.USAGE
        elif kind == "subnet_count":
            out[kind] = placement.subnet_id.source
        else:
            out[kind] = placement.region.source if kind == "region" else placement.zone.source
    return dict(sorted(out.items()))
