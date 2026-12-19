"""What the estimate engine reads from a graph and how it turns a resource into CEL inputs.

The engine depends on :class:`EstimateGraph`, the part of the stack graph it needs, so it
works with the full graph model and with small graphs built in tests.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any, Protocol

from stackweight.models.resource import Resource
from stackweight.models.values import AttrValue, JSONValue, Source, Unknown

__all__ = [
    "EstimateGraph",
    "attribute_activation",
    "input_sources",
    "plain_value",
    "usage_activation",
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

    def region_of(self, address: str) -> str | None:
        """Return the resource's region, or ``None`` when not known."""
        ...


def plain_value(value: AttrValue) -> JSONValue | Unknown:
    """Return the attribute's value, or an ``Unknown`` with its reason when it is unknown."""
    if value.is_unknown:
        return Unknown.of(value.reason or "unknown")
    return value.value


def attribute_activation(attributes: Mapping[str, AttrValue]) -> dict[str, Any]:
    """Return attribute values by name for CEL.

    Provider defaults for nested blocks are stored under dotted names
    (``root_block_device.volume_type``); they are merged into the first block, where
    Terraform keeps a nested block's arguments, without replacing values written in code.
    """
    out: dict[str, Any] = {}
    dotted: list[tuple[list[str], JSONValue | Unknown]] = []
    for name in sorted(attributes):
        if "." in name:
            dotted.append((name.split("."), plain_value(attributes[name])))
        else:
            out[name] = plain_value(attributes[name])
    for path, value in sorted(dotted, key=lambda item: len(item[0])):
        out[path[0]] = _merge(out.get(path[0]), path[1:], value)
    return out


def _merge(container: Any, path: list[str], value: Any) -> Any:  # noqa: ANN401
    if isinstance(container, Unknown):
        return container
    key, rest = path[0], path[1:]
    if isinstance(container, dict):
        block = dict(container)
        if rest:
            block[key] = _merge(block.get(key), rest, value)
        elif key not in block:
            block[key] = value
        return block
    if isinstance(container, list) and container and isinstance(container[0], dict):
        return [_merge(container[0], path, value), *container[1:]]
    if container is None or container == []:
        return [_merge({}, path, value)]
    return container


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


def input_sources(references: Iterable[str], resource: Resource) -> dict[str, Source]:
    """Return where each input read by ``references`` came from.

    Args:
        references: Dotted paths read by a component's expressions (``attrs.size``,
            ``usage.requests``, ``region``).
        resource: The resource the component prices.

    Returns:
        Attribute names, ``usage.<key>``, ``region`` and ``zone`` mapped to their source.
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
    return dict(sorted(out.items()))
