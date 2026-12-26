"""Turn a resource into the plain values that catalog expressions read.

A resource's attributes carry provenance (:class:`~stackweight.models.values.AttrValue`). CEL
needs plain values, so this module strips provenance and turns every unknown attribute into
an :class:`~stackweight.models.values.Unknown` carrying its reason; an expression that reads it
then returns that unknown instead of guessing.

Defaults for nested blocks are stored under dotted names (``root_block_device.volume_type``)
so their provenance stays separate from the block written in code. :func:`plain_attributes`
merges them into the first block, which is where Terraform's nested blocks keep their
arguments: ``attrs.root_block_device[0].volume_type``.

An attribute set to null counts as not set, as it does in Terraform and Ansible: a module
passes ``kms_key_id = null`` on when its caller gives none. Such keys are left out, so
``has()`` is false for them and the provider's default applies.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

__all__ = [
    "placement_values",
    "plain_attributes",
    "plain_value",
    "resource_activation",
    "subnet_count",
]

from stackweight.models.resource import NOT_SET, Resource
from stackweight.models.values import AttrValue, JSONValue, Source, Unknown


def plain_value(value: AttrValue) -> Any:  # noqa: ANN401
    """Return the attribute's value, or an ``Unknown`` with its reason when it is unknown.

    A block with one argument known only after apply keeps the others: the parser records the
    block with that argument as ``${reference}``, and only that argument becomes unknown.
    """
    if not value.is_unknown:
        return value.value
    reason = Unknown.of(value.reason or "unknown")
    kept = value.value
    if isinstance(kept, list) and kept and all(isinstance(block, dict) for block in kept):
        return [_known_parts(block, reason) for block in kept]
    return reason


def _known_parts(value: JSONValue, reason: Unknown) -> Any:  # noqa: ANN401
    """Return ``value`` with every text that holds a reference replaced by ``reason``."""
    if isinstance(value, dict):
        return {k: _known_parts(v, reason) for k, v in value.items()}
    if isinstance(value, list):
        if any(isinstance(v, str) and "${" in v for v in value):
            return reason
        return [_known_parts(v, reason) for v in value]
    return reason if isinstance(value, str) and "${" in value else value


_NUMBERS: Final = frozenset({int, float, bool})
_FLAGS: Final = {"true": True, "false": False}


def plain_attributes(attributes: Mapping[str, AttrValue]) -> dict[str, Any]:
    """Return attribute values by name with dotted defaults merged into their blocks.

    Names are visited in sorted order, so the result does not depend on the input's order.
    """
    out: dict[str, Any] = {}
    dotted: list[tuple[list[str], JSONValue | Unknown]] = []
    for name in sorted(attributes):
        attribute = attributes[name]
        value: Any = attribute.value
        if attribute.source is Source.UNKNOWN:
            value = _without_nulls(plain_value(attribute))
        elif type(value) not in _NUMBERS:
            value = _without_nulls(value)
        if value is None:
            continue
        if "." in name:
            dotted.append((name.split("."), value))
        else:
            out[name] = value
    dotted.sort(key=lambda item: len(item[0]))
    for path, value in dotted:
        out[path[0]] = _merge(out.get(path[0]), path[1:], value)
    return out


def _without_nulls(value: Any) -> Any:  # noqa: ANN401
    """Return ``value`` without the keys of its blocks that are null.

    ``"true"`` and ``"false"`` written as text become what they mean, as in the provider's tool.
    """
    if isinstance(value, str):
        return _FLAGS.get(value, value)
    if isinstance(value, dict):
        return {k: _without_nulls(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [_without_nulls(v) for v in value]
    return value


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


def subnet_count(resource: Resource) -> int | Unknown:
    """Return how many subnets the resource is placed in.

    The subnet ids themselves are often known only after apply, but the parser still records
    which subnet resources are referenced in ``placement.subnet_id``, so the count is known
    even when ``attrs.subnets`` is not. A load balancer in two subnets has two zone nodes and
    two public addresses whatever their ids turn out to be.
    """
    value = resource.placement.subnet_id
    if value.is_unknown:
        if value.reason == NOT_SET:
            return Unknown.of("the code does not say its subnets")
        return Unknown.of(value.reason or "subnets not known")
    if isinstance(value.value, list):
        return len({str(v) for v in value.value})
    if isinstance(value.value, str) and value.value:
        return 1
    return Unknown.of("subnets not known")


def placement_values(resource: Resource) -> dict[str, Any]:
    """Return ``region`` and ``zone`` as plain values or unknowns."""
    return {
        "region": plain_value(resource.placement.region),
        "zone": plain_value(resource.placement.zone),
    }


def resource_activation(resource: Resource) -> dict[str, Any]:
    """Return the activation for default and expansion conditions.

    The names are ``attrs``, ``region`` and ``zone``.
    """
    return {"attrs": plain_attributes(resource.attributes), **placement_values(resource)}
