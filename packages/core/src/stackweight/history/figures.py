"""What one evaluation says about a system of several deployments, for a page or a terminal.

The agent shows these before a push, worked out on the machine or by the server; both use
:func:`figures`, so both show the same.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from decimal import Decimal
from typing import Annotated, Final

from pydantic import BaseModel, ConfigDict, PlainSerializer

from stackweight.estimate.model import Estimate, Flow, ResourceState
from stackweight.graph.distance import round_trip
from stackweight.history.capacity import evaluation_capacity, unsized
from stackweight.history.measure import total
from stackweight.history.model import Limit
from stackweight.history.system import live_stack
from stackweight.history.words import labels_of
from stackweight.load.definitions import CompiledDefinitions
from stackweight.load.engine import LoadResult
from stackweight.models.left_out import LeftOut
from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.resource import ProviderName, Resource
from stackweight.providers import OUTSIDE, PRICED_PROVIDERS
from stackweight.scenario.evaluator import Evaluation
from stackweight.scenario.model import Scenario

__all__ = ["Crossing", "DeploymentFigures", "Figures", "figures", "owner_of"]

type Money = Annotated[Decimal, PlainSerializer(str, return_type=str)]

_GB: Final = 1e9


class _Model(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


class DeploymentFigures(_Model):
    """One deployment of the live system.

    Attributes:
        name: The deployment.
        usd: What it costs a month; ``None`` when nothing in it has a price.
        unpriced: How many of its resources have a part without a price.
        loaded: Whether the load definition reaches it.
        used: Share of its fullest limit at the peak.
    """

    name: str
    usd: Money | None
    unpriced: int = 0
    loaded: bool = False
    used: float | None = None


class Crossing(_Model):
    """Data one deployment sends another on a different cloud."""

    source: str
    target: str
    source_cloud: ProviderName
    target_cloud: ProviderName
    gb_per_month: float
    adds_ms: float | None
    usd: Money | None
    """``None`` when a part of it has no price."""


class Figures(_Model):
    """The total, what it holds, and what is missing from both.

    Attributes:
        total_usd: The monthly total of the live system.
        holds_users: Users it holds before its first limit is reached; ``None`` also when
            ``unsized`` names a server.
        needs_users: Users the load definition asks for.
        first: The limit that is reached first.
        unsized: Short names of the servers that do some of the work and whose size is not known.
        unpriced: Short names of what has no price at all.
        partly_priced: Short names of what has a part without a price.
        left_out: What the code asks for that was not read or is not known, so that no figure here
            holds it.
        without_prices: Clouds in the system with no price list at all.
        with_prices: Clouds in the system with one.
        deployments: Each live deployment, in order.
        crossings: What goes from one cloud to another, the most first.
    """

    total_usd: Money
    holds_users: float | None = None
    needs_users: float | None = None
    first: Limit | None = None
    unsized: list[str] = []
    unpriced: list[str] = []
    partly_priced: list[str] = []
    left_out: list[LeftOut] = []
    without_prices: list[ProviderName] = []
    with_prices: list[ProviderName] = []
    deployments: list[DeploymentFigures] = []
    crossings: list[Crossing] = []


def owner_of(stack: ParsedStack) -> dict[str, str]:
    """Return the deployment of each address, the only one's name when there is one."""
    only = stack.deployments[0].name if len(stack.deployments) == 1 else None
    found = {r.address: r.deployment or only for r in stack.resources}
    return {address: name for address, name in found.items() if name is not None}


def _whole(address: str) -> str:
    """Return the resource a derived node or a part belongs to."""
    return address.partition("#")[0]


def _region(resource: Resource) -> str | None:
    value = resource.placement.region.value
    return value if isinstance(value, str) else None


def _text(resource: Resource, name: str) -> str | None:
    found = resource.attributes.get(name)
    return found.value if found is not None and isinstance(found.value, str) else None


def _delay(
    source: tuple[ProviderName, str | None], target: tuple[ProviderName, str | None]
) -> float | None:
    if source[1] is None or target[1] is None:
        return None
    trip = round_trip((source[0], source[1]), (target[0], target[1]))
    return trip.ms if trip is not None else None


def _clusters(stack: ParsedStack) -> dict[str, tuple[ProviderName, str | None]]:
    """Return the cloud and region of the cluster each Kubernetes deployment runs on."""
    clouds: dict[str, ProviderName] = {"eks": "aws", "aks": "azure", "gke": "gcp"}
    out: dict[str, tuple[ProviderName, str | None]] = {}
    for d in stack.deployments:
        cloud = clouds.get(d.platform or "")
        if cloud is None:
            continue
        own = [r for r in stack.resources if r.deployment == d.name]
        regions = [_region(r) for r in own if r.provider == cloud]
        # A cluster that no code makes has its region in its settings: somebody named it.
        regions += [_text(r, "region") for r in own if r.type == "kubernetes_cluster"]
        out[d.name] = cloud, next((g for g in regions if g is not None), None)
    return out


type _Pair = tuple[str, str, ProviderName, ProviderName]


def _crossings(
    estimate: Estimate,
    load: LoadResult | None,
    owners: Mapping[str, str],
    resources: Mapping[str, Resource],
    clusters: Mapping[str, tuple[ProviderName, str | None]],
) -> list[Crossing]:
    if load is None:
        return []

    def place(name: str, resource: Resource) -> tuple[ProviderName, str | None]:
        """Return the cloud and region something runs in; a pod is where its cluster is."""
        if resource.provider == "kubernetes" and name in clusters:
            return clusters[name]
        return resource.provider, _region(resource)

    def ends(flow: Flow) -> tuple[_Pair, float | None] | None:
        a, b = resources.get(_whole(flow.source)), resources.get(_whole(flow.target))
        if a is None or b is None or OUTSIDE in (a.provider, b.provider):
            return None
        one, two = owners.get(a.address), owners.get(b.address)
        if one is None or two is None or one == two:
            return None
        here, there = place(one, a), place(two, b)
        if here[0] == there[0]:
            return None
        return (one, two, here[0], there[0]), _delay(here, there)

    sent: dict[_Pair, float] = {}
    slowest: dict[_Pair, float | None] = {}
    costs: dict[_Pair, list[Decimal | None]] = {}
    for flow in load.routing.flows:
        found = ends(flow)
        if found is None or not flow.bytes_per_month:
            continue
        pair, delay = found
        sent[pair] = sent.get(pair, 0.0) + flow.bytes_per_month
        delays = [d for d in (delay, slowest.get(pair)) if d is not None]
        slowest[pair] = max(delays, default=None)
    for item in estimate.line_items:
        found = ends(item.flow) if item.flow is not None else None
        if found is not None:
            costs.setdefault(found[0], []).append(item.monthly_usd)
    out = []
    for pair, amount in sorted(sent.items(), key=lambda s: (-s[1], s[0])):
        parts = costs.get(pair, [None])
        known = [c for c in parts if c is not None]
        out.append(
            Crossing(
                source=pair[0],
                target=pair[1],
                source_cloud=pair[2],
                target_cloud=pair[3],
                gb_per_month=amount / _GB,
                adds_ms=slowest[pair],
                usd=total(known) if len(known) == len(parts) else None,
            )
        )
    return out


def _reached(load: LoadResult | None, owners: Mapping[str, str]) -> set[str]:
    if load is None:
        return set()
    found = {address for address, _ in load.routing.demand}
    found |= {address for address, _ in load.routing.op_rates}
    found |= {end for flow in load.routing.flows for end in (flow.source, flow.target)}
    return {owners[a] for f in found if (a := _whole(f)) in owners}


def figures(
    evaluation: Evaluation,
    stack: ParsedStack,
    definitions: CompiledDefinitions | None = None,
    scenario: Scenario | None = None,
    *,
    price_lists: Collection[str] | None = None,
) -> Figures:
    """Return the figures of an evaluated system.

    Args:
        evaluation: The evaluation of ``stack``.
        stack: The whole system, copies included; only the live part is in the figures.
        definitions: The load definition it was made with.
        scenario: The scenario it was made with; the baseline when not given.
        price_lists: The clouds there is a price list for; those something was priced from when
            not given.
    """
    looked_at = scenario or Scenario(name="baseline", is_baseline=True)
    live = live_stack(stack)
    owners = owner_of(live)
    resources = {r.address: r for r in live.resources}
    estimate, load = evaluation.estimate, evaluation.load
    costs: dict[str, list[Decimal]] = {}
    bare = {_whole(a) for a, s in estimate.resource_states.items() if s is ResourceState.UNPRICED}
    gaps = set(bare)
    for item in estimate.line_items:
        address = _whole(item.address)
        if item.monthly_usd is None:
            gaps.add(address)
        elif address in owners:
            costs.setdefault(owners[address], []).append(item.monthly_usd)
    held = evaluation_capacity(evaluation, definitions, looked_at, stack)
    used: dict[str, float] = {}
    for limit in held.limits if held is not None else ():
        name = owners.get(_whole(limit.address))
        if name is not None:
            used[name] = max(used.get(name, 0.0), limit.used)
    reached = _reached(load, owners)
    labels = labels_of(live.resources)
    clouds: set[ProviderName] = {r.provider for r in live.resources if r.mode == "managed"}
    priced = estimate.snapshot_ids.keys() if price_lists is None else price_lists
    listed = [p for p in PRICED_PROVIDERS if p in clouds]
    return Figures(
        total_usd=estimate.totals.total_usd,
        holds_users=held.holds_users if held is not None else None,
        needs_users=held.users if held is not None else None,
        first=held.first if held is not None else None,
        unsized=[labels[a] for a in unsized(load) if a in labels],
        unpriced=sorted(labels[a] for a in bare if a in labels),
        partly_priced=sorted(labels[a] for a in gaps - bare if a in labels),
        left_out=estimate.coverage.left_out,
        without_prices=[p for p in listed if p not in priced],
        with_prices=[p for p in listed if p in priced],
        deployments=[
            DeploymentFigures(
                name=d.name,
                usd=total(costs[d.name]) if d.name in costs else None,
                unpriced=sum(owners.get(a) == d.name for a in gaps),
                loaded=d.name in reached,
                used=used.get(d.name),
            )
            for d in live.deployments
        ],
        crossings=_crossings(estimate, load, owners, resources, _clusters(live)),
    )
