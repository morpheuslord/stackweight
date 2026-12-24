"""Walking one relation: where each unit of an operation lands, as fractions.

A walk starts from a source distribution (``internet`` for clients outside the stack, the
resources that handle the action's API requests, or the resources it runs on) and follows the
relation's ``to`` hop, each ``then`` hop, ``miss_to`` (and the hops after it) and
``replicate_to``. It returns, as fractions of the operation's rate, what each resource
handles, the hop-to-hop pairs data moves along, what passes through each ``via`` resource and
what could not be served. :class:`~stackweight.load.routing.Router`
multiplies the fractions by each action's rate.

Work stays where it is: a source that is itself one of a hop's targets keeps its whole share
(a worker's own CPU time), whatever the split, except ``all``.

Splits: ``even`` divides each source's share equally among the available targets; ``all``
gives every target the full share; ``weighted`` divides by ``weights`` (a target with no
weight gets none; with no weight at all it falls back to ``even``); ``by_zone`` sends each
source's share to the targets in the source's zone and divides it among every target when
there are none there (or the source's zone is not known).

Excluded targets: a split over several targets redistributes to the ones still on; when
every target is excluded the share is unserved with reason ``target_excluded``. Replicas
and ``all`` splits do not redistribute: an excluded replica's share is unserved.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final, Literal

from stackweight.load.schema import HopDef, RelationDef, Target
from stackweight.load.targets import resolve_target, target_key
from stackweight.models.resource import Resource

__all__ = ["EXTERNAL", "Lost", "Pair", "Reason", "TargetResolver", "Walk", "walk_relation"]

EXTERNAL: Final = "internet"
"""The name used for clients and services outside the stack."""

type Reason = Literal["target_excluded", "no_match"]


@dataclass(frozen=True, slots=True)
class Pair:
    """A share of units moving from one end to another along a relation."""

    source: str
    target: str
    fraction: float
    first_hop: bool


@dataclass(frozen=True, slots=True)
class Lost:
    """A share of units that no resource serves."""

    reason: Reason
    target: str
    fraction: float


@dataclass(slots=True)
class Walk:
    """The result of walking one relation from one source distribution.

    Attributes:
        handled: Fraction of the units each resource handles (hops, misses and replicas).
        pairs: Hop-to-hop movements, sources first.
        via: Fraction of the units passing through each ``via`` resource, and from which
            source, as ``(source, via, fraction)``.
        lost: Shares nobody serves.
        route: Every address a ``to`` or ``then`` hop handles.
        last: The fraction handled at each target of the last ``to``/``then`` hop.
    """

    handled: dict[str, float] = field(default_factory=dict)
    pairs: list[Pair] = field(default_factory=list)
    via: list[tuple[str, str, float]] = field(default_factory=list)
    lost: list[Lost] = field(default_factory=list)
    route: set[str] = field(default_factory=set)
    last: dict[str, float] = field(default_factory=dict)


class TargetResolver:
    """Resolves targets against one graph, caching results, and knows each address's zone."""

    def __init__(
        self,
        resources: Mapping[str, Resource],
        zone_of: Callable[[str], str | None],
        excluded: frozenset[str],
    ) -> None:
        """Keep the graph's resources, its zone lookup and the excluded addresses."""
        self._resources = {a: r for a, r in resources.items() if r.mode == "managed"}
        self._zone_of = zone_of
        self._zones: dict[str, str | None] = {}
        self._cache: dict[str, list[str]] = {}
        self.excluded = excluded

    def resolve(self, target: Target) -> list[str]:
        """Return the sorted addresses ``target`` matches."""
        key = target_key(target)
        found = self._cache.get(key)
        if found is None:
            found = resolve_target(target, self._resources)
            self._cache[key] = found
        return found

    def zone(self, address: str) -> str | None:
        """Return the single known zone of ``address``, or None."""
        if address not in self._zones:
            self._zones[address] = self._zone_of(address) if address in self._resources else None
        return self._zones[address]

    def other_provider(self, source: str, target: str) -> bool:
        """Whether both ends are resources of different platforms."""
        a, b = self._resources.get(source), self._resources.get(target)
        return a is not None and b is not None and a.provider != b.provider

    def is_resource(self, address: str) -> bool:
        """Whether ``address`` is a managed resource in the graph."""
        return address in self._resources


type Split = Literal["even", "weighted", "by_zone", "all"]


def _shares(
    resolver: TargetResolver,
    source: str,
    targets: Sequence[str],
    split: Split,
    weights: Mapping[str, float] | None,
) -> list[tuple[str, float]]:
    """Return how one source's units divide among ``targets`` (all available)."""
    if split == "all":
        return [(t, 1.0) for t in targets]
    if source in targets:
        return [(source, 1.0)]
    if split == "weighted" and weights:
        total = sum(weights.get(t, 0.0) for t in targets)
        if total > 0:
            return [(t, weights.get(t, 0.0) / total) for t in targets if weights.get(t, 0.0)]
    chosen = list(targets)
    if split == "by_zone":
        zone = resolver.zone(source)
        same = [t for t in targets if zone is not None and resolver.zone(t) == zone]
        chosen = same or chosen
    return [(t, 1.0 / len(chosen)) for t in chosen]


def _hop(
    resolver: TargetResolver,
    sources: Mapping[str, float],
    target: Target,
    split: Split,
    weights: Mapping[str, float] | None,
    out: Walk,
    *,
    first: bool,
) -> dict[str, float]:
    """Move ``sources`` to ``target``; return the fractions arriving at each target."""
    total = sum(sources.values())
    matched = resolver.resolve(target)
    text = target_key(target)
    if not matched:
        out.lost.append(Lost("no_match", text, total))
        return {}
    available = [t for t in matched if t not in resolver.excluded]
    if split == "all":
        for gone in (t for t in matched if t in resolver.excluded):
            out.lost.append(Lost("target_excluded", gone, total))
    if not available:
        if split != "all":
            out.lost.append(Lost("target_excluded", text, total))
        return {}
    arrived: dict[str, float] = {}
    for source, fraction in sources.items():
        for t, share in _shares(resolver, source, available, split, weights):
            amount = fraction * share
            arrived[t] = arrived.get(t, 0.0) + amount
            out.pairs.append(Pair(source, t, amount, first))
    return arrived


def _add(into: dict[str, float], values: Mapping[str, float]) -> None:
    for address, fraction in values.items():
        into[address] = into.get(address, 0.0) + fraction


def _via(
    resolver: TargetResolver, sources: Mapping[str, float], vias: Sequence[Target], out: Walk
) -> None:
    for via in vias:
        matched = resolver.resolve(via)
        total = sum(sources.values())
        if not matched:
            out.lost.append(Lost("no_match", target_key(via), total))
            continue
        available = [v for v in matched if v not in resolver.excluded]
        if not available:
            out.lost.append(Lost("target_excluded", target_key(via), total))
            continue
        for source, fraction in sources.items():
            for v, share in _shares(resolver, source, available, "by_zone", None):
                out.via.append((source, v, fraction * share))


def walk_relation(
    resolver: TargetResolver, relation: RelationDef, sources: Mapping[str, float]
) -> Walk:
    """Walk ``relation`` from ``sources``; see the module docstring.

    Args:
        resolver: Target resolution, zones and excluded addresses for the graph.
        relation: The relation to follow.
        sources: Where the units start, as fractions summing to 1.

    Returns:
        The walk, in fractions of the operation's rate.
    """
    out = Walk()
    if relation.to is None:
        _via(resolver, sources, relation.vias(), out)
        return out
    first = _hop(resolver, sources, relation.to, relation.split, relation.weights, out, first=True)
    _add(out.handled, first)
    out.route.update(first)
    out.last = dict(first)
    if not first:
        return out
    if relation.vias():
        _via(resolver, sources, relation.vias(), out)
    miss = relation.miss_hop()
    if miss is not None and relation.miss_ratio:
        ratio = relation.miss_ratio
        missed: dict[str, float] = {a: f * ratio for a, f in first.items()}
        hop: HopDef | None = miss
        while hop is not None and missed:
            missed = _hop(resolver, missed, hop.to, hop.split, hop.weights, out, first=False)
            _add(out.handled, missed)
            hop = hop.then
    for replica in relation.replicas():
        _add(out.handled, _hop(resolver, first, replica, "all", None, out, first=False))
    current, then = first, relation.then
    while then is not None and current:
        current = _follow(resolver, current, then, out)
        then = then.then
    return out


def _follow(
    resolver: TargetResolver, current: Mapping[str, float], hop: HopDef, out: Walk
) -> dict[str, float]:
    arrived = _hop(resolver, current, hop.to, hop.split, hop.weights, out, first=False)
    _add(out.handled, arrived)
    out.route.update(arrived)
    out.last = dict(arrived)
    return arrived
