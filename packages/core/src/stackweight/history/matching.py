"""Pairing the resources of two versions of a system.

The same address is the same resource. What is left is paired by what it is: the same name in
the cloud, the same name in the code under another module, root or framework, and last the
settings and neighbours of resources of one type. So a move to another framework, or a rename,
is not everything removed and everything added.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Callable, Hashable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Final

from stackweight.history.identity import identities
from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.resource import Resource
from stackweight.providers import canonical_type

__all__ = ["Matching", "local_address", "match_stacks", "own_address"]

_FRAMEWORKS: Final = frozenset({"ansible", "cloudformation", "cdk", "arm", "bicep", "kubernetes"})
_MOST_PAIRS: Final = 40_000
"""Pairs of one type compared by likeness; beyond this only equal ones are paired."""
_LIKE_ENOUGH: Final = 0.6
_INDEX: Final = re.compile(r"\[[^\]]*\]$")
_WORDS: Final = re.compile(r"[a-z0-9]+")


@dataclass(slots=True)
class Matching:
    """Which resource of the later version each one of the earlier version is.

    Attributes:
        pairs: Earlier address to later address.
        renamed: How many of them have two different addresses.
        added: Later addresses with no earlier one.
        removed: Earlier addresses with no later one.
    """

    pairs: dict[str, str] = field(default_factory=dict)
    renamed: int = 0
    added: list[str] = field(default_factory=list)
    removed: list[str] = field(default_factory=list)


def local_address(address: str) -> str:
    """Return an address without the root or deployment in front of it."""
    head, mark, rest = address.partition(":")
    return rest if mark and "[" not in head and "#" not in head else address


def _homes(stack: ParsedStack) -> dict[str, str]:
    """Return the deployment of each resource; a system of one leaves it out."""
    only = stack.deployments[0].name if len(stack.deployments) == 1 else None
    return {r.address: home for r in stack.resources if (home := r.deployment or only) is not None}


def own_address(address: str) -> str:
    """Return an address as it is when its deployment stands alone, without the framework."""
    head, mark, rest = address.partition(".")
    return local_address(rest if mark and head in _FRAMEWORKS else address)


def _unique(
    old: Mapping[str, Resource],
    new: Mapping[str, Resource],
    key: Callable[[Resource], Hashable | None],
) -> list[tuple[str, str]]:
    """Pair resources whose key only one resource on each side has."""
    groups: tuple[dict[Hashable, list[str]], dict[Hashable, list[str]]] = ({}, {})
    for side, found in zip((old, new), groups, strict=True):
        for address, resource in side.items():
            value = key(resource)
            if value is not None:
                found.setdefault(value, []).append(address)
    return [
        (addresses[0], groups[1][value][0])
        for value, addresses in groups[0].items()
        if len(addresses) == 1 and len(groups[1].get(value, ())) == 1
    ]


def _kind(resource: Resource) -> tuple[str, str]:
    return resource.mode, canonical_type(resource.type)


def _cloud_key(resource: Resource) -> Hashable | None:
    for identity in identities(resource, common=True):
        return _kind(resource), identity.family, identity.value, identity.place
    return None


def _tag_key(resource: Resource) -> Hashable | None:
    tags = resource.attributes.get("tags")
    if tags is None or not isinstance(tags.value, dict):
        return None
    name = tags.value.get("Name") or tags.value.get("name")
    return (_kind(resource), name) if isinstance(name, str) and "${" not in name else None


def _words(resource: Resource) -> frozenset[str]:
    text = f"{resource.name} {_tag_name(resource)}".lower().replace("_", " ").replace("-", " ")
    own = set(_WORDS.findall(resource.type.lower().replace("_", " ")))
    return frozenset(w for w in _WORDS.findall(text) if w not in own)


def _tag_name(resource: Resource) -> str:
    tags = resource.attributes.get("tags")
    if tags is None or not isinstance(tags.value, dict):
        return ""
    name = tags.value.get("Name")
    return name if isinstance(name, str) else ""


def _plain(resource: Resource) -> dict[str, str]:
    out: dict[str, str] = {}
    for name, value in resource.attributes.items():
        if (
            name in ("tags", "tags_all", "effective_labels")
            or value.value is None
            or "${" in str(value.value)
        ):
            continue
        out[name] = str(value.value).lower()
    for part, placed in (("zone", resource.placement.zone), ("region", resource.placement.region)):
        if isinstance(placed.value, str):
            out[f"placement.{part}"] = placed.value
    return out


def _alike(a: dict[str, str], b: dict[str, str]) -> float:
    both = a.keys() & b.keys()
    if not both:
        return 0.0
    return sum(a[k] == b[k] for k in both) / len(both)


def _all_equal(facts: Mapping[str, tuple[dict[str, str], frozenset[str]]]) -> bool:
    """Whether all of these resources have the same settings."""
    first, *others = (plain for plain, _ in facts.values())
    return all(other == first for other in others)


class _Neighbours:
    """What each resource is connected to, in terms of the pairs found so far."""

    def __init__(self, stack: ParsedStack) -> None:
        self.of: dict[str, set[str]] = defaultdict(set)
        for edge in stack.edges:
            self.of[edge.source].add(edge.target)
            self.of[edge.target].add(edge.source)


def _by_likeness(
    old: Mapping[str, Resource],
    new: Mapping[str, Resource],
    pairs: Mapping[str, str],
    around: tuple[_Neighbours, _Neighbours],
) -> list[tuple[str, str]]:
    """Pair resources of one type by settings, names and neighbours, the closest first."""
    by_kind: dict[tuple[str, str], tuple[list[str], list[str]]] = {}
    for i, side in enumerate((old, new)):
        for address, resource in side.items():
            by_kind.setdefault(_kind(resource), ([], []))[i].append(address)
    found: list[tuple[str, str]] = []
    paired = set(pairs.values())
    near_new = {b: around[1].of.get(b, set()) & paired for b in new}
    for lefts, rights in by_kind.values():
        if not lefts or not rights or len(lefts) * len(rights) > _MOST_PAIRS:
            continue
        scored: list[tuple[float, str, str]] = []
        facts = {a: (_plain(old[a]), _words(old[a])) for a in lefts}
        others = {b: (_plain(new[b]), _words(new[b])) for b in rights}
        # One server, or several that nothing tells apart: under another name they are the same.
        only = len(lefts) == len(rights) and _all_equal(facts) and _all_equal(others)
        for a in lefts:
            mine, words = facts[a]
            near = {pairs[n] for n in around[0].of.get(a, ()) if n in pairs}
            for b in rights:
                theirs, their_words = others[b]
                named = words & their_words
                close = near & near_new[b]
                score = 0.5 * _alike(mine, theirs)
                if words and their_words:
                    score += 0.3 * len(named) / min(len(words), len(their_words))
                every = near | near_new[b]
                score += 0.2 * (len(close) / len(every) if every else 0.5)
                # Two servers that only share a size are two servers.
                if named or (only and (close or not every)):
                    scored.append((score, a, b))
        taken: set[str] = set()
        for score, a, b in sorted(scored, key=lambda s: (-s[0], s[1], s[2])):
            if score >= _LIKE_ENOUGH and a not in taken and b not in taken:
                taken |= {a, b}
                found.append((a, b))
    return found


def _index_groups(
    old: Mapping[str, Resource], new: Mapping[str, Resource]
) -> Iterable[tuple[str, str]]:
    """Pair ``x`` with ``x[0]``: a resource that got or lost its ``count``."""
    for a, resource in old.items():
        base = _INDEX.sub("", a)
        for b in (base, f"{base}[0]"):
            if b != a and b in new and _kind(new[b]) == _kind(resource):
                yield a, b
                break


def match_stacks(before: ParsedStack, after: ParsedStack) -> Matching:
    """Pair the resources of ``before`` with those of ``after``."""
    old = {r.address: r for r in before.resources}
    new = {r.address: r for r in after.resources}
    pairs: dict[str, str] = {}

    def take(found: Iterable[tuple[str, str]]) -> None:
        for a, b in found:
            if a in old and b in new:
                pairs[a] = b
                del old[a], new[b]

    homes = _homes(before), _homes(after)
    both = {*homes[0].values()} & {*homes[1].values()}

    def apart(a: str, b: str) -> bool:
        """Whether two resources are in two deployments that both versions have.

        The first deployment of a framework has no name in its addresses. When that is another
        one now, the same address means another resource.
        """
        one, two = homes[0].get(a), homes[1].get(b)
        return one != two and one in both and two in both

    def here(side: int, name: str) -> dict[str, Resource]:
        left = (old, new)[side]
        return {a: r for a, r in left.items() if homes[side].get(a) == name}

    take(
        [
            (a, a)
            for a, r in old.items()
            if a in new and _kind(new[a]) == _kind(r) and not apart(a, a)
        ]
    )
    if old and new:
        for name in sorted(both):
            mine = here(0, name), here(1, name)
            take(_unique(*mine, lambda r: (_kind(r), own_address(r.address))))
        take([(a, b) for a, b in _index_groups(old, new) if not apart(a, b)])
        take(_unique(old, new, lambda r: (_kind(r), local_address(r.address))))
        take(_unique(old, new, _cloud_key))
        take(_unique(old, new, _tag_key))
        around = _Neighbours(before), _Neighbours(after)
        for _ in range(3):  # each round knows more neighbours than the one before
            if not old or not new:
                break
            found = _by_likeness(old, new, pairs, around)
            if not found:
                break
            take(found)
    return Matching(
        pairs=pairs,
        renamed=sum(a != b for a, b in pairs.items()),
        added=sorted(new),
        removed=sorted(old),
    )
