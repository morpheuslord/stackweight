"""Reading a resource's settings and following its references, for the load model."""

from __future__ import annotations

import math
from collections.abc import Iterator, Mapping
from typing import Any, Protocol

from stackweight.catalog.activation import plain_attributes
from stackweight.models.graph import Edge, EdgeKind
from stackweight.models.resource import Resource
from stackweight.models.values import Unknown

__all__ = ["Links", "LoadGraph", "at", "number", "text"]


class LoadGraph(Protocol):
    """What the load model needs from a graph. ``StackGraph`` satisfies it."""

    @property
    def resources(self) -> Mapping[str, Resource]:
        """Resources by address."""
        ...

    @property
    def edges(self) -> list[Edge]:
        """Edges between them."""
        ...

    def region_of(self, address: str) -> str | None:
        """Return the resource's known region, or None."""
        ...


def at(value: object, *path: str) -> Any:  # noqa: ANN401
    """Return the value at ``path`` in nested blocks; None when missing or unknown.

    A list of blocks is read at its first block, as Terraform's nested blocks are.
    """
    for key in path:
        if isinstance(value, list):
            value = value[0] if value else None
        if not isinstance(value, Mapping):
            return None
        value = value.get(key)
    return None if isinstance(value, Unknown) else value


def number(value: object) -> float | None:
    """Return a number, or text that is one; None for anything else, infinity included."""
    if isinstance(value, bool):
        return None
    if not isinstance(value, int | float | str):
        return None
    try:
        found = float(value)
    except (ValueError, OverflowError):
        return None
    return found if math.isfinite(found) else None


def text(value: object) -> str | None:
    """Return text, or None for anything else."""
    return value if isinstance(value, str) and value else None


class Links:
    """References between resources in both directions, and their plain settings."""

    def __init__(self, graph: LoadGraph) -> None:
        """Index the graph's references."""
        self.graph = graph
        self._out: dict[str, list[tuple[str, str]]] = {}
        self._into: dict[str, list[tuple[str, str]]] = {}
        self._attrs: dict[str, dict[str, Any]] = {}
        self._types: dict[str, list[str]] | None = None
        self._named: dict[tuple[str, str], dict[str, list[str]]] = {}
        self._sends: dict[str, list[tuple[str, str]]] = {}
        self._gets: dict[str, list[tuple[str, str]]] = {}
        for edge in graph.edges:
            if edge.kind in (EdgeKind.NETWORK, EdgeKind.DATA_FLOW):
                name = edge.attribute or ""
                self._sends.setdefault(edge.source, []).append((edge.target, name))
                self._gets.setdefault(edge.target, []).append((edge.source, name))
            if edge.kind is not EdgeKind.REFERENCE:
                continue
            name = edge.attribute or ""
            self._out.setdefault(edge.source, []).append((edge.target, name))
            self._into.setdefault(edge.target, []).append((edge.source, name))

    def attrs(self, address: str) -> dict[str, Any]:
        """Return a resource's settings as plain values, unknown ones as ``Unknown``."""
        found = self._attrs.get(address)
        if found is None:
            resource = self.graph.resources.get(address)
            found = plain_attributes(resource.attributes) if resource is not None else {}
            self._attrs[address] = found
        return found

    def typed(self, type_: str) -> list[str]:
        """Return every resource of exactly ``type_``, sorted."""
        if self._types is None:
            self._types = {}
            for address in sorted(self.graph.resources):
                kind = self.graph.resources[address].type
                self._types.setdefault(kind, []).append(address)
        return self._types.get(type_, [])

    def by_text(self, type_: str, attribute: str) -> Mapping[str, list[str]]:
        """Return the resources of a type by the text that an attribute of theirs holds."""
        found = self._named.get((type_, attribute))
        if found is None:
            found = self._named[type_, attribute] = {}
            for address in self.typed(type_):
                value = text(self.attrs(address).get(attribute))
                if value is not None:
                    found.setdefault(value, []).append(address)
        return found

    def _typed(
        self, pairs: list[tuple[str, str]], types: tuple[str, ...], attribute: str | None
    ) -> Iterator[str]:
        for address, name in pairs:
            resource = self.graph.resources.get(address)
            if resource is None or not resource.type.startswith(types):
                continue
            if attribute is None or name.split(".")[0].split("[")[0] == attribute:
                yield address

    def used_by(self, address: str, *types: str, attribute: str | None = None) -> list[str]:
        """Return the resources of ``types`` that ``address`` refers to."""
        return sorted(set(self._typed(self._out.get(address, []), types, attribute)))

    def users_of(self, address: str, *types: str, attribute: str | None = None) -> list[str]:
        """Return the resources of ``types`` that refer to ``address``.

        A type is a prefix, so ``aws_autoscaling_policy`` also matches a longer name.
        """
        return sorted(set(self._typed(self._into.get(address, []), types, attribute)))

    def senders_to(self, address: str, *types: str) -> list[str]:
        """Return the resources of ``types`` that send requests to ``address``.

        Those are the links that carry traffic: a Service to the pods it selects, an ingress to
        its Services, an application to a Service it calls.
        """
        return sorted(set(self._typed(self._gets.get(address, []), types, None)))
