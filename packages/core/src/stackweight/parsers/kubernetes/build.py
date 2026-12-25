"""Build resources, edges and unknown records from a root's Kubernetes objects."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field

from stackweight.kubernetes.describe import (
    CUSTOM,
    WORKLOAD_TYPES,
    describe_object,
    is_configuration,
    limit_defaults,
    resource_type,
)
from stackweight.kubernetes.links import Item, link
from stackweight.kubernetes.pods import ContainerDefaults, Facts, mapping
from stackweight.models.graph import Edge
from stackweight.models.parsed_stack import StackWarning, UnknownRecord
from stackweight.models.resource import Resource
from stackweight.models.values import AttrValue, JSONValue, Origin, Source, Unknown
from stackweight.parsers.kubernetes.objects import KubeObject, ObjectSet, last_wins

__all__ = ["Built", "address_of", "build"]

_MAX_LISTED = 5
_FLAGS = {"replicas_by_default": "replicas"}


@dataclass(slots=True)
class Built:
    """What a root's objects became."""

    resources: list[Resource] = field(default_factory=list)
    edges: list[Edge] = field(default_factory=list)
    unknowns: list[UnknownRecord] = field(default_factory=list)
    warnings: list[StackWarning] = field(default_factory=list)


def address_of(type_: str, item: KubeObject) -> str:
    """Return ``<type>.<namespace>/<name>``, without the namespace for cluster-wide kinds."""
    name = f"{item.namespace}/{item.name}" if item.namespace else item.name
    if type_ == CUSTOM:
        name = f"{item.kind.lower()}.{name}"
    return f"{type_}.{name}"


def _attribute(value: JSONValue | Unknown, origin: Origin, *, default: bool) -> AttrValue:
    if isinstance(value, Unknown):
        return AttrValue.unknown(value.reason_text(), origin)
    return AttrValue(value=value, source=Source.DEFAULT if default else Source.CODE, origin=origin)


def _attributes(item: KubeObject, facts: Facts) -> dict[str, AttrValue]:
    by_default = {target for flag, target in _FLAGS.items() if facts.get(flag)}
    out = {
        "name": _attribute(item.name, item.origin, default=False),
        "namespace": _attribute(item.namespace, item.origin, default=False),
    }
    for name, value in facts.items():
        if name not in _FLAGS:
            out[name] = _attribute(value, item.origin, default=name in by_default)
    return out


def _listed(names: Iterable[str]) -> str:
    found = sorted(names)
    more = f" and {len(found) - _MAX_LISTED} more" if len(found) > _MAX_LISTED else ""
    return ", ".join(found[:_MAX_LISTED]) + more


def _defaults(objects: Iterable[KubeObject]) -> dict[str, ContainerDefaults]:
    return {
        o.namespace: limit_defaults(mapping(o.data.get("spec")))
        for o in objects
        if resource_type(o.group, o.kind) == "kubernetes_limit_range"
    }


def build(found: ObjectSet) -> Built:
    """Turn a root's objects into resources; the last of two same objects wins."""
    objects, replaced = last_wins(found.objects)
    out = Built()
    for old in replaced:
        out.warnings.append(
            StackWarning(
                code="kubernetes_replaced",
                message=f"{old.kind} {old.name} is declared again later; the last one is used",
                origin=old.origin,
            )
        )
    limits = _defaults(objects)
    items: list[Item] = []
    custom: Counter[str] = Counter()
    silent: dict[str, list[str]] = {"CPU": [], "memory": []}
    for item in objects:
        type_ = resource_type(item.group, item.kind)
        if type_ == CUSTOM:
            if is_configuration(item.group, item.kind):
                continue
            custom[f"{item.kind} ({item.group or 'core'})"] += 1
            facts: Facts = {"api_group": item.group, "kind": item.kind}
        else:
            facts = describe_object(type_, item.data, limits.get(item.namespace))
        address = address_of(type_, item)
        attributes = _attributes(item, facts)
        out.resources.append(
            Resource(
                address=address,
                provider="kubernetes",
                type=type_,
                name=item.name,
                attributes=attributes,
                source_ref=item.origin,
            )
        )
        out.unknowns += [
            UnknownRecord(address=address, attribute=n, reason=v.reason or "", fillable=True)
            for n, v in attributes.items()
            if v.is_unknown
        ]
        if type_ in WORKLOAD_TYPES:
            for word, name in (("CPU", "no_cpu_request"), ("memory", "no_memory_request")):
                if name in facts:
                    silent[word].append(item.name)
        plain = {n: v.value for n, v in attributes.items() if not v.is_unknown}
        items.append(Item(address, type_, item.namespace, item.name, plain))
    out.edges = link(items)
    out.warnings += _notes(custom, silent)
    return out


def _notes(custom: Counter[str], silent: dict[str, list[str]]) -> list[StackWarning]:
    notes = [
        StackWarning(
            code="kubernetes_custom_resource",
            message=(
                f"{count} of kind {kind}: its operator decides what runs, so what it costs "
                "is not known"
            ),
        )
        for kind, count in sorted(custom.items())
    ]
    for word, names in silent.items():
        if names:
            verb = "asks" if len(names) == 1 else "ask"
            notes.append(
                StackWarning(
                    code="kubernetes_no_request",
                    message=(
                        f"{_listed(names)} {verb} for no {word}, so the scheduler sets nothing "
                        "aside and the node count leaves it out"
                    ),
                )
            )
    return notes
