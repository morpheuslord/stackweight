"""Following what one resource writes about another: references, names and nested blocks."""

from __future__ import annotations

import json
import re
from collections.abc import Iterable, Iterator, Mapping
from typing import Any, Final

from stackweight.models.graph import EdgeKind
from stackweight.models.resource import Resource
from stackweight.timeline.links import LoadGraph

__all__ = ["Names", "blocks", "first", "noticed", "number", "plain", "strings"]

_PIECE: Final = re.compile(r"\$\{([^{}]+)\}")
_CAPITAL: Final = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_AFTER_APPLY: Final = "known after apply: "
_NAMED_BY: Final = (
    *("name", "arn", "id", "identifier", "function_name", "bucket", "dns_name", "self_link"),
    *("default_hostname", "hostname", "container_name", "node_name"),
)
_STARTING_COUNTS: Final = (
    *("desired_capacity", "desired_count", "min_size", "instances", "target_size", "replicas"),
    *("instance_count", "capacity", "min_replicas"),
)


def blocks(value: object, *path: str) -> list[Mapping[str, Any]]:
    """Return the blocks at ``path``: a list of them, or the one there is."""
    if path:
        return [b for outer in blocks(value) for b in blocks(outer.get(path[0]), *path[1:])]
    if isinstance(value, Mapping):
        return [value]
    return [v for v in value if isinstance(v, Mapping)] if isinstance(value, list) else []


def plain(value: Any) -> Any:  # noqa: ANN401
    """Return blocks with the names an API gives its fields written as Terraform writes them."""
    if isinstance(value, Mapping):
        return {_CAPITAL.sub("_", str(k)).lower(): plain(v) for k, v in value.items()}
    return [plain(v) for v in value] if isinstance(value, list) else value


def first(value: object, *path: str) -> Mapping[str, Any]:
    """Return the first block at ``path``, or an empty one."""
    return next(iter(blocks(value, *path)), {})


def strings(value: object) -> tuple[str, ...]:
    """Return a text or a list of texts as texts."""
    if isinstance(value, str):
        return (value,) if value else ()
    return (
        tuple(str(v) for v in value if isinstance(v, str | int)) if isinstance(value, list) else ()
    )


def number(value: object, default: float) -> float:
    """Return a number, or text that is one; ``default`` when it is not given."""
    if isinstance(value, bool) or value is None:
        return default
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return default


def noticed(every: float, fails: float, cached: float = 0.0) -> float:
    """Return the average seconds until callers leave a failed place.

    It fails somewhere between two checks, ``fails`` checks have to fail in a row, and callers
    keep the old answer for what is left of the ``cached`` seconds a name may be kept.
    """
    return every * (fails - 0.5) + cached / 2


class Names:
    """The stack's resources by type, by reference and by the names the code calls them."""

    def __init__(self, graph: LoadGraph) -> None:
        """Index ``graph``."""
        self.resources: Mapping[str, Resource] = graph.resources
        self.region_of = graph.region_of
        self._types: dict[str, list[str]] = {}
        self._called: dict[tuple[str, str], list[str]] = {}
        for address, resource in graph.resources.items():
            if resource.mode != "managed" or resource.derived_from is not None:
                continue
            self._types.setdefault(resource.type, []).append(address)
            for name in _NAMED_BY:
                value = self.get(address, name)
                if isinstance(value, str) and "${" not in value:
                    self._called.setdefault((resource.type, value.lower()), []).append(address)
        self._out: dict[str, list[tuple[str, str]]] = {}
        self._into: dict[str, list[tuple[str, str]]] = {}
        self._across: dict[str, list[tuple[str, str]]] = {}
        for edge in graph.edges:
            if edge.kind is EdgeKind.REFERENCE:
                self._out.setdefault(edge.source, []).append((edge.target, edge.attribute or ""))
                self._into.setdefault(edge.target, []).append((edge.source, edge.attribute or ""))
            elif edge.kind is EdgeKind.NETWORK:
                self._across.setdefault(edge.source, []).append((edge.target, edge.attribute or ""))

    def of_type(self, *types: str) -> list[str]:
        """Return the addresses of the resources of these types."""
        return [a for t in types for a in self._types.get(t, ())]

    def type_of(self, address: str) -> str:
        """Return a resource's type; empty for one that is not there."""
        found = self.resources.get(address)
        return found.type if found is not None else ""

    def get(self, address: str, name: str) -> Any:  # noqa: ANN401
        """Return a setting as the code writes it, with references as ``${address.attribute}``."""
        resource = self.resources.get(address)
        found = resource.attributes.get(name) if resource is not None else None
        return found.value if found is not None else None

    def blocks(self, address: str, name: str) -> list[Mapping[str, Any]]:
        """Return the blocks of a setting."""
        return blocks(self.get(address, name))

    def text(self, address: str, name: str) -> str:
        """Return a text setting, or an empty one."""
        value = self.get(address, name)
        return value if isinstance(value, str) else ""

    def in_text(self, value: object) -> list[str]:
        """Return the resources that a text refers to, in its order."""
        if not isinstance(value, str):
            return []
        whole = value.removeprefix(_AFTER_APPLY)
        found = (self._address(p) for p in (_PIECE.findall(whole) or [whole]))
        return list(dict.fromkeys(a for a in found if a is not None))

    def _address(self, text: str) -> str | None:
        while text:
            if text in self.resources:
                return text
            text = text.rpartition(".")[0]
        return None

    def named(self, value: object, *types: str) -> list[str]:
        """Return the resources of ``types`` a value names: by reference, or by a name they have.

        Args:
            value: Text, or a list of texts.
            types: The types to look for; every type counts when none is given.
        """
        out: list[str] = []
        for text in strings(value):
            found = self.in_text(text)
            if types:
                found = [a for a in found if self.type_of(a) in types]
                if not found:
                    # an id that ends in the name: /subscriptions/../x, projects/p/../x
                    for called in (text.lower(), text.lower().rstrip("/").rpartition("/")[2]):
                        found = [a for t in types for a in self._called.get((t, called), ())]
                        if found:
                            break
            out += found
        return list(dict.fromkeys(out))

    def used(self, address: str, *types: str, attribute: str = "") -> list[str]:
        """Return the resources of ``types`` that ``address`` refers to."""
        return self._linked(self._out, address, types, attribute)

    def users(self, address: str, *types: str, attribute: str = "") -> list[str]:
        """Return the resources of ``types`` that refer to ``address``."""
        return self._linked(self._into, address, types, attribute)

    def across(self, address: str, attribute: str) -> list[str]:
        """Return what ``address`` sends traffic to, by the setting that says so."""
        return self._linked(self._across, address, (), attribute)

    def _linked(
        self,
        edges: Mapping[str, list[tuple[str, str]]],
        address: str,
        types: tuple[str, ...],
        attribute: str,
    ) -> list[str]:
        return sorted(
            {
                other
                for other, name in edges.get(address, ())
                if (not types or self.type_of(other) in types)
                and (not attribute or re.split(r"[.\[]", name)[0] == attribute)
            }
        )

    def one(self, address: str, name: str, *types: str) -> str | None:
        """Return the one resource that a setting names, by its text or else by its reference."""
        found = self.named(self.get(address, name), *types)
        if not found:
            found = self.used(address, *types, attribute=name)
        return found[0] if len(found) == 1 else None

    def by_owner(self, types: Iterable[str], name: str, *owners: str) -> dict[str, list[str]]:
        """Return the resources of ``types`` by the one each names in the setting ``name``."""
        out: dict[str, list[str]] = {}
        for address in self.of_type(*types):
            owner = self.one(address, name, *owners)
            if owner is not None:
                out.setdefault(owner, []).append(address)
        return out

    def count(self, address: str) -> float:
        """Return how many instances a group starts with, 1 when the code doesn't say."""
        for name in _STARTING_COUNTS:
            value = self.get(address, name)
            if isinstance(value, int | float) and not isinstance(value, bool) and value > 0:
                return float(value)
        return 1.0

    def document(self, address: str, name: str) -> Mapping[str, Any]:
        """Return a setting that is a JSON document, whether it is kept as text or not."""
        value = self.get(address, name)
        if isinstance(value, str) and value.lstrip().startswith("{") and len(value) < 5_000_000:
            try:
                value = json.loads(value)
            except (ValueError, RecursionError):
                return {}
        return value if isinstance(value, Mapping) else {}

    def everything(self) -> Iterator[tuple[str, Resource]]:
        """Yield every resource."""
        yield from self.resources.items()
