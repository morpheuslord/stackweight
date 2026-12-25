"""What goes from one cloud to another, what it costs and how long it takes."""

from __future__ import annotations

from collections.abc import Collection, Mapping
from decimal import Decimal

from stackweight.estimate.model import Estimate, Flow, LineItem
from stackweight.graph.distance import round_trip
from stackweight.load.engine import LoadResult
from stackweight.models.resource import ProviderName, Resource
from stackweight_server.history.views import CloudCrossing

_GB = 1e9

type _Pair = tuple[ProviderName, ProviderName]


def _clouds(flow: Flow, resources: Mapping[str, Resource]) -> _Pair | None:
    source, target = resources.get(flow.source), resources.get(flow.target)
    if source is None or target is None or source.provider == target.provider:
        return None
    return source.provider, target.provider


def _region(resource: Resource) -> str | None:
    value = resource.placement.region.value
    return value if isinstance(value, str) else None


def delay_ms(source: Resource, target: Resource) -> float | None:
    """Return the round trip between two resources, or ``None`` when a place is not known."""
    here, there = _region(source), _region(target)
    if here is None or there is None:
        return None
    trip = round_trip((source.provider, here), (target.provider, there))
    return trip.ms if trip is not None else None


def is_in(
    item: LineItem, crossings: Collection[CloudCrossing], resources: Mapping[str, Resource]
) -> bool:
    """Whether a cost is part of one of these crossings; one without a price has no costs."""
    pair = _clouds(item.flow, resources) if item.flow is not None else None
    return any((c.source, c.target) == pair and c.usd is not None for c in crossings)


def crossings_of(
    estimate: Estimate, load: LoadResult | None, resources: Mapping[str, Resource]
) -> list[CloudCrossing]:
    """Return the data between each two clouds in a month, the most first.

    The time added is the slowest of the pairs that talk to each other. The cost is ``None``
    when a part of it has no price, so a missing price never reads as free.
    """
    if load is None:
        return []
    sent: dict[_Pair, float] = {}
    slowest: dict[_Pair, float | None] = {}
    for flow in load.routing.flows:
        pair = _clouds(flow, resources)
        if pair is None or not flow.bytes_per_month:
            continue
        sent[pair] = sent.get(pair, 0.0) + flow.bytes_per_month
        found = delay_ms(resources[flow.source], resources[flow.target])
        known = slowest.get(pair)
        slowest[pair] = max((x for x in (found, known) if x is not None), default=None)
    costs: dict[_Pair, list[Decimal | None]] = {}
    for item in estimate.line_items:
        pair = _clouds(item.flow, resources) if item.flow is not None else None
        if pair is not None:
            costs.setdefault(pair, []).append(item.monthly_usd)
    out = []
    for pair, amount in sorted(sent.items(), key=lambda s: (-s[1], s[0])):
        items = costs.get(pair, [None])
        known_costs = [c for c in items if c is not None]
        out.append(
            CloudCrossing(
                source=pair[0],
                target=pair[1],
                gb_per_month=amount / _GB,
                adds_ms=slowest[pair],
                usd=sum(known_costs, Decimal(0)) if len(known_costs) == len(items) else None,
            )
        )
    return out
