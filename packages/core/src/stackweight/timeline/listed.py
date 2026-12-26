"""The list of what changes its size by itself, per provider, and what of it isn't followed.

``data/scaling/<provider>.yaml`` has an entry for every part of a service that can grow or shrink
by itself. An entry is ``followed`` when a played load changes its size the way the provider
documents, and ``named`` when it doesn't: the result of a load then has a ``scaling`` gap with the
reason, so nobody takes a size that stays for one that was worked out.
"""

from __future__ import annotations

import importlib.resources
import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass, fields
from datetime import date
from functools import cache
from typing import Any, Final, Literal

from stackweight.timeline.links import Links, at, number, text
from stackweight.timeline.model import Pool
from stackweight.timeline.names import base_of
from stackweight.yamlsafe import load_yaml

__all__ = ["ITSELF", "Listed", "listed", "note_listed", "scaling_list"]

ITSELF: Final = "itself"
"""What scales a resource when no other resource has to ask for it."""

_NAMES: Final = (
    "arn",
    "cluster_id",
    "cluster_identifier",
    "cluster_name",
    "function_name",
    "id",
    "name",
    "replication_group_id",
    "table_name",
)
"""Attributes with a name that a scalable target may give in its id."""

type State = Literal["followed", "named"]


@dataclass(frozen=True, slots=True)
class Listed:
    """One part of a service that changes its size by itself.

    Attributes:
        type: The resource type, as in the Terraform provider; the other formats map to it.
        what: The part of it that grows or shrinks, in plain words.
        state: ``followed`` or ``named``.
        by: The resource types of which one must refer to it, or :data:`ITSELF`.
        why: For ``named`` the reason, as a sentence that ends the gap; for ``followed`` how.
        source: The provider's page.
        read: The day it was read.
        when: Paths of settings, with dots between blocks; it scales when one of them is set. A
            path may end in ``=value`` to ask for that value.
        loaded: Name it only where the load reaches it, even when the code asks for it.
        dimension: A part of the scalable dimension that the resource in ``by`` must have.
        least: The paths of its fewest units, in it or in what is named in ``by``.
        most: The same for its most units.
        unit: What these count.
    """

    type: str
    what: str
    state: State
    by: tuple[str, ...]
    why: str
    source: str
    read: date
    when: tuple[str, ...] = ()
    loaded: bool = False
    dimension: str | None = None
    least: tuple[str, ...] = ()
    most: tuple[str, ...] = ()
    unit: str = "units"

    @property
    def key(self) -> str:
        """Its name in the list: the type and the part."""
        return f"{self.type}: {self.what}"

    @property
    def is_asked_for(self) -> bool:
        """Whether the code has to ask for it, so that it doesn't happen by default."""
        return bool(self.when) or self.by != (ITSELF,)


def _texts(value: object) -> tuple[str, ...]:
    if value is None:
        return ()
    return tuple(str(v) for v in value) if isinstance(value, list) else (str(value),)


def _entry(raw: Mapping[str, Any]) -> Listed:
    known = {f.name for f in fields(Listed)}
    if odd := sorted(set(raw) - known):
        msg = f"{raw.get('type')}: unknown fields {', '.join(odd)} in the list of what scales"
        raise ValueError(msg)
    if raw["state"] not in ("followed", "named"):
        msg = f"{raw['type']}: the state {raw['state']!r} is not followed or named"
        raise ValueError(msg)
    lists = {name: _texts(raw.get(name)) for name in ("when", "least", "most")}
    given: dict[str, Any] = {**raw, "by": _texts(raw.get("by", ITSELF)), **lists}
    return Listed(**given)


@cache
def scaling_list(provider: str) -> tuple[Listed, ...]:
    """Return the entries of a provider; empty when it has no list."""
    name = f"{provider}.yaml"
    file = importlib.resources.files("stackweight.timeline") / "data" / "scaling" / name
    if not file.is_file():
        return ()
    entries: Sequence[Mapping[str, Any]] = load_yaml(file.read_text("utf-8")) or ()
    return tuple(_entry(raw) for raw in entries)


@cache
def _by_type(provider: str) -> Mapping[str, tuple[Listed, ...]]:
    out: dict[str, tuple[Listed, ...]] = {}
    for entry in scaling_list(provider):
        out[entry.type] = (*out.get(entry.type, ()), entry)
    return out


def listed(provider: str, type_: str) -> tuple[Listed, ...]:
    """Return what of a resource type changes its size by itself.

    What the clouds call a cluster and its nodes is in the list of Kubernetes.
    """
    found = _by_type(provider).get(type_, ())
    if provider == "kubernetes":
        return found
    return found + _by_type("kubernetes").get(type_, ())


def _set(attrs: Mapping[str, Any], path: str) -> bool:
    """Return whether a setting has a value that switches something on, or the one asked for."""
    where, _, wanted = path.partition("=")
    found = at(attrs, *where.split("."))
    if wanted:
        return str(found).lower() == wanted.lower()
    return found not in (None, False, 0, "", [], {})


def _askers(entry: Listed, address: str, links: Links) -> Iterator[str]:
    """Yield the resources that make this part of ``address`` scale."""
    own = links.attrs(address)
    names = {n for key in _NAMES if (n := text(own.get(key))) is not None}
    for kind in entry.by:
        if kind == ITSELF:
            continue
        near = {*links.users_of(address, kind), *links.used_by(address, kind)}
        # A scalable target names what it scales in text: ``service/shop/web``.
        for known, found in links.by_text(kind, "resource_id").items():
            if names.intersection((known, re.split("[/:]", known)[-1])):
                near.update(found)
        for asker in sorted(near):
            dimension = text(links.attrs(asker).get("scalable_dimension")) or ""
            if entry.dimension is None or entry.dimension in dimension:
                yield asker


def _range(entry: Listed, holders: Sequence[Mapping[str, Any]]) -> str:
    """Return the fewest and most units the code allows, as the end of a sentence."""

    def bound(paths: Sequence[str]) -> float | None:
        found = (number(at(h, *path.split("."))) for path in paths for h in holders)
        return next((n for n in found if n is not None), None)

    least, most = bound(entry.least), bound(entry.most)
    if most is None:
        return ""
    low = f"between {least:g} and " if least is not None and least != most else "up to "
    return f" The code allows {low}{most:g} {entry.unit}."


def _missing(entry: Listed, address: str, links: Links, loaded: bool) -> str | None:
    """Return the gap of a named entry at a resource, or None when it doesn't scale there."""
    own = links.attrs(address)
    askers = list(_askers(entry, address, links))
    asked = bool(askers) or any(_set(own, path) for path in entry.when)
    if not (asked if entry.is_asked_for else loaded) or (entry.loaded and not loaded):
        return None
    of = f" ({askers[0]})" if askers else ""
    told = _range(entry, [own, *(links.attrs(a) for a in askers)])
    end = "." if told else ""
    return f"the scaling of {entry.what}{of} is not followed: {entry.why}{end}{told}"


def note_listed(
    links: Links, pools: Sequence[Pool], pool_of: Mapping[str, int]
) -> list[tuple[str, str, str]]:
    """Return a ``scaling`` gap for each named part of the stack's resources.

    What scales without being asked is named where the load reaches it. What the code asks for
    is named in any case, because it changes the cost.

    Args:
        links: The references of the stack.
        pools: The groups under load.
        pool_of: The position of the group of each address under load.
    """
    gaps: dict[tuple[str, str], tuple[str, str, str]] = {}
    for address, resource in links.graph.resources.items():
        if resource.derived_from is not None:
            continue  # what stands beside it for its price has the same settings
        for entry in listed(resource.provider, resource.type):
            if entry.state != "named":
                continue
            index = pool_of.get(address)
            label = pools[index].label if index is not None else base_of(address)
            if (label, entry.what) in gaps:
                continue
            missing = _missing(entry, address, links, index is not None)
            if missing is not None:
                gaps[label, entry.what] = (label, "scaling", missing)
    return list(gaps.values())
