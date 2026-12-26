"""Read rules and policies out of a graph, following references that are not applied yet.

Before a stack is applied, ids and ARNs are not known. The parser keeps a reference as text,
``${aws_s3_bucket.media.arn}/*``, and an edge to the resource it names; :class:`GraphReader`
resolves either to the resource's address.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping
from typing import Any, Final

from stackweight.catalog.activation import plain_value
from stackweight.characters import load_json
from stackweight.graph.build import StackGraph
from stackweight.models.graph import EdgeKind
from stackweight.models.resource import Resource
from stackweight.models.values import Unknown

__all__ = ["GraphReader", "as_list", "blocks", "strings"]

_REFERENCE: Final = re.compile(r"\$\{([^{}]+)\}")
_NAME_ATTRIBUTES: Final = (
    *("name", "bucket", "function_name", "id", "arn", "identifier", "cluster_identifier"),
    *("account_id", "email", "family", "table_name"),
)


def as_list(value: object) -> list[Any]:
    """Return a value as a list: ``None`` is empty, anything but a list is one item."""
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def blocks(value: object) -> list[Mapping[str, Any]]:
    """Return nested blocks, written as a list, one object or a map of objects."""
    return [v for v in as_list(value) if isinstance(v, Mapping)]


def strings(value: object) -> list[str]:
    """Return the strings of a value that is one string or a list of them."""
    return [str(v) for v in as_list(value) if isinstance(v, str | int) and v != ""]


class GraphReader:
    """Looks up resources by type, by name and by the references of an attribute."""

    def __init__(self, graph: StackGraph) -> None:
        """Index ``graph``."""
        self.graph = graph
        self._by_type: dict[str, list[Resource]] = {}
        self._names: dict[tuple[str, str], str] = {}
        for resource in graph.resources.values():
            if resource.derived_from is not None:
                continue
            self._by_type.setdefault(resource.type, []).append(resource)
            for name in _NAME_ATTRIBUTES:
                value = self.known(resource, name)
                if isinstance(value, str) and value:
                    self._names.setdefault((resource.type, value), resource.address)
        self._refs: dict[tuple[str, str | None], list[str]] = {}
        self._back: dict[str, list[str]] = {}
        for edge in graph.edges:
            if edge.kind is EdgeKind.REFERENCE:
                self._refs.setdefault((edge.source, edge.attribute), []).append(edge.target)
                self._refs.setdefault((edge.source, None), []).append(edge.target)
                self._back.setdefault(edge.target, []).append(edge.source)

    def of_type(self, *types: str) -> Iterator[Resource]:
        """Yield the resources of the given types, in address order per type."""
        for type_ in types:
            yield from self._by_type.get(type_, ())

    def known(self, resource: Resource, name: str) -> object:
        """Return an attribute's plain value, or ``None`` when it is not set or not known."""
        value = resource.attributes.get(name)
        plain = plain_value(value) if value is not None else None
        return None if isinstance(plain, Unknown) else plain

    def tree(self, resource: Resource, name: str) -> object:
        """Return an attribute with references kept as text and other unknowns as ``None``."""
        value = resource.attributes.get(name)
        return None if value is None else value.value

    def unknown_reason(self, resource: Resource, name: str) -> str | None:
        """Return why an attribute is not known, or ``None`` when it is known or not set."""
        value = resource.attributes.get(name)
        return value.reason if value is not None and value.is_unknown else None

    def references(self, resource: Resource | str, name: str | None, *types: str) -> list[str]:
        """Return what an attribute (or any, for ``None``) refers to, of ``types`` if given."""
        address = resource if isinstance(resource, str) else resource.address
        found = self._refs.get((address, name), ())
        return [
            t
            for t in dict.fromkeys(found)
            if t in self.graph.resources and (not types or self.graph.resources[t].type in types)
        ]

    def referrers(self, address: str, *types: str) -> list[Resource]:
        """Return the resources that refer to ``address``, of ``types`` if given."""
        found = (self.graph.resources.get(a) for a in dict.fromkeys(self._back.get(address, ())))
        return [r for r in found if r is not None and (not types or r.type in types)]

    def named(self, name: str, types: Iterable[str]) -> str | None:
        """Return the resource of one of ``types`` whose name, id or ARN is ``name``."""
        return next((self._names[t, name] for t in types if (t, name) in self._names), None)

    def in_text(self, text: str) -> list[str]:
        """Return the addresses that ``${address.attribute}`` parts of a text name."""
        out = []
        for part in _REFERENCE.findall(text):
            address = part.rpartition(".")[0]
            if address in self.graph.resources:
                out.append(address)
        return out

    def targets(self, resource: Resource, name: str, *types: str) -> list[str]:
        """Return the resources of ``types`` an attribute names, by reference or by name."""
        found = self.references(resource, name, *types)
        if found:
            return found
        named = (self.named(t, types) for t in strings(self.known(resource, name)))
        return [a for a in named if a is not None]

    def document(self, resource: Resource, name: str) -> Mapping[str, Any] | None:
        """Return a JSON document attribute as an object, or ``None`` when it is not known."""
        return parse_document(self.tree(resource, name))


def parse_document(value: object) -> Mapping[str, Any] | None:
    """Read a policy document given as JSON text or as an object."""
    if isinstance(value, Mapping):
        return value
    if not isinstance(value, str) or not value.lstrip().startswith("{"):
        return None
    try:
        loaded = load_json(value)
    except ValueError:
        return None
    return loaded if isinstance(loaded, Mapping) else None
