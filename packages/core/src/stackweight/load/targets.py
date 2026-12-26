"""Resolving relation targets to resource addresses.

A target is one of:

- an exact address, such as ``aws_db_instance.main`` or ``aws_db_instance.main#standby``;
- an address without an index, such as ``aws_instance.api``, which also matches every
  instance ``aws_instance.api[...]`` that ``count`` or ``for_each`` made;
- a pattern with ``*``: ``[*]`` matches any one index (``[0]``, ``["a"]``, the placeholder
  ``[*]``) and a bare ``*`` matches any run of characters within one address segment;
- a selector ``{type, tags}``: every managed resource of that type, declared in the stack
  (not derived), whose tags hold each listed key with the listed value (Google Cloud's labels
  and the tags a provider block gives to everything count too); with
  ``derived`` (``standby``, ``node``), the derived nodes of that kind of those resources.

A Kubernetes Ingress, Gateway or Service stands for what answers behind it, the load balancer
the cloud makes for it or the workloads it selects
(:func:`stackweight.kubernetes.states.stand_ins`).

Data sources never match. Results are sorted, so routing is deterministic.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from functools import lru_cache
from typing import Final, Protocol

from stackweight.kubernetes.states import ENTRY_TYPES, stand_ins
from stackweight.load.schema import SelectorDef, Target
from stackweight.load.targets_schema import GroupDef
from stackweight.models.resource import Resource
from stackweight.models.values import JSONValue
from stackweight.providers import canonical_type

__all__ = ["ResourceGraph", "resolve_target", "target_key"]


class ResourceGraph(Protocol):
    """What target resolution needs from a graph: resources by address.

    ``stackweight.graph.build.StackGraph`` satisfies this protocol.
    """

    @property
    def resources(self) -> Mapping[str, Resource]:
        """Resources by address."""
        ...


@lru_cache(maxsize=1024)
def _pattern(text: str) -> re.Pattern[str]:
    out: list[str] = []
    i = 0
    while i < len(text):
        if text.startswith("[*]", i):
            out.append(r"\[[^\]]*\]")
            i += 3
        elif text[i] == "*":
            out.append(r"[^.\[\]#]*")
            i += 1
        else:
            out.append(re.escape(text[i]))
            i += 1
    return re.compile("".join(out))


@lru_cache(maxsize=1024)
def _indexed(text: str) -> re.Pattern[str]:
    return re.compile(re.escape(text) + r"\[[^\]]*\]")


_TAG_MAPS: Final = (
    *("tags_all", "effective_labels"),  # with those the provider block sets for everything
    *("resource_labels", "user_labels", "labels", "tags"),
)
"""Where resources hold their tags; Google Cloud calls them labels. A later one wins."""


def _tags(resource: Resource) -> dict[str, JSONValue]:
    """Return a resource's tags, whatever its cloud and its type call them.

    One tag built from a value known only once deployed leaves the others readable.
    """
    found: dict[str, JSONValue] = {}
    settings = resource.attributes.get("settings")  # of a Cloud SQL instance
    first = settings.value[0] if settings and isinstance(settings.value, list) else None
    if isinstance(first, dict) and isinstance(labels := first.get("user_labels"), dict):
        found.update(labels)
    for name in _TAG_MAPS:
        value = resource.attributes.get(name)
        if value is not None and isinstance(value.value, dict):
            found.update(value.value)
    blocks = resource.attributes.get("tag")  # of an Auto Scaling group, one for each tag
    for block in blocks.value if blocks and isinstance(blocks.value, list) else []:
        if isinstance(block, dict) and isinstance(key := block.get("key"), str):
            found[key] = block.get("value")
    return found


def _tags_match(resource: Resource, wanted: Mapping[str, str]) -> bool:
    if not wanted:
        return True
    tags = _tags(resource)
    return all(tags.get(key) == value for key, value in wanted.items())


def resolve_target(target: Target, resources: Mapping[str, Resource]) -> list[str]:
    """Return the sorted addresses of the managed resources ``target`` names.

    Args:
        target: An address, address pattern or selector.
        resources: Resources by address.

    Returns:
        Matching addresses, sorted; empty when nothing matches.
    """
    if isinstance(target, str):
        exact = resources.get(target)
        if exact is not None and exact.mode == "managed":
            return stand_ins(target, resources) if exact.type in ENTRY_TYPES else [target]
    named = _named(target, resources)
    if any(resources[a].type in ENTRY_TYPES for a in named):
        managed = {a: r for a, r in resources.items() if r.mode == "managed"}
        return sorted({s for a in named for s in stand_ins(a, managed)})
    return named


def _named(target: Target, resources: Mapping[str, Resource]) -> list[str]:
    """Return the sorted addresses that ``target`` itself matches."""
    if isinstance(target, GroupDef):
        return sorted(
            a for a in target.addresses if a in resources and resources[a].mode == "managed"
        )
    if isinstance(target, SelectorDef):
        managed = {a: r for a, r in resources.items() if r.mode == "managed"}
        wanted = canonical_type(target.type)
        chosen = {
            a
            for a, r in managed.items()
            if r.derived_from is None and r.type == wanted and _tags_match(r, target.tags)
        }
        if target.derived is None:
            return sorted(chosen)
        prefix = f"#{target.derived}"
        return sorted(
            a
            for a, r in managed.items()
            if r.derived_from in chosen and a.removeprefix(r.derived_from).startswith(prefix)
        )
    regex = _pattern(target) if "*" in target else _indexed(target)
    start = target.split("*", 1)[0]  # rules most addresses out without the pattern
    return sorted(
        a
        for a, r in resources.items()
        if a.startswith(start) and r.mode == "managed" and regex.fullmatch(a)
    )


def target_key(target: Target) -> str:
    """Return a stable text form of ``target``, for messages and cycle checks."""
    if isinstance(target, GroupDef):
        return " + ".join(target.addresses)
    if isinstance(target, SelectorDef):
        tags = ",".join(f"{k}={v}" for k, v in sorted(target.tags.items()))
        derived = f", derived={target.derived}" if target.derived else ""
        return f"{{type={target.type}" + (f", tags={tags}" if tags else "") + derived + "}"
    return target
