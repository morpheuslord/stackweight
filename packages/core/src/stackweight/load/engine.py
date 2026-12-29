"""The load engine facade: drivers to routing to utilisation, bottlenecks and usage.

:meth:`LoadEngine.evaluate` runs one scenario's load: it resolves drivers, computes action
rates, routes operations, compares demand with capacity, ranks bottlenecks (with saturation
scales unless asked not to), builds the division matrix and the usage for pricing, and, when
the inputs (or else the definitions) carry a time profile, the time-of-day series. Sweeps
need cost per point, so the evaluator computes them (:mod:`stackweight.scenario.evaluator`).
"""

from __future__ import annotations

import math
from collections.abc import Collection, Mapping, Sequence

from pydantic import BaseModel, ConfigDict, Field

from stackweight.benchmarks.declared import DeclaredLimits
from stackweight.benchmarks.source import BenchmarkSource
from stackweight.catalog import Catalog
from stackweight.estimate.model import UsageMap
from stackweight.estimate.platform_traffic import PlatformTraffic
from stackweight.graph.build import StackGraph
from stackweight.kubernetes.limits import PodLimits
from stackweight.load.always import Staying, growth, steady_actions
from stackweight.load.bottlenecks import (
    Bottleneck,
    rank_bottlenecks,
    saturation_scales,
)
from stackweight.load.bottlenecks import with_saturation as fill_saturation
from stackweight.load.capacity import Utilisation, utilisation
from stackweight.load.cluster import ClusterRows
from stackweight.load.definitions import CompiledDefinitions
from stackweight.load.division import (
    DivisionMatrix,
    division_matrix,
    usage_from_load,
    with_definition_usage,
)
from stackweight.load.drivers import LoadInputs, action_rates, resolve_drivers, resolve_peak_factor
from stackweight.load.joined import hop_shares
from stackweight.load.relations import validate_against_graph
from stackweight.load.requests import (
    HandOffTrace,
    HopShare,
    RequestTrace,
    handoff_traces,
    request_traces,
)
from stackweight.load.routing import Router, RoutingResult
from stackweight.load.schema import Diagnostic
from stackweight.load.sweep import LoadBasis
from stackweight.load.trace import TraceNode, TraceStore
from stackweight.load.unread import unread_usage
from stackweight.pricing.source import PriceSource
from stackweight.progress import StepCallback
from stackweight.timeline.build import build_model
from stackweight.timeline.carried import settled_with_scaling
from stackweight.timeline.empty_cache import with_empty_cache
from stackweight.timeline.model import LoadModel, Pool
from stackweight.timeline.sizes import Sizes, at_start, sizes_of
from stackweight.timeline.steady import (
    ActionLatency,
    HandedOut,
    LimitUse,
    Settled,
    handed_out,
    limits_at,
    steady_latency,
)

__all__ = ["LoadEngine", "LoadResult", "TimeOfDayPoint", "stored_bytes", "time_of_day"]


class TimeOfDayPoint(BaseModel):
    """Load at one hour of an average day.

    Attributes:
        hour: The hour, 0 to 23.
        scale: The hour's multiplier of average load.
        util_peak_max: The highest utilisation at that hour among assessable pairs; None
            when no pair is assessable.
        top_address: The resource with that utilisation.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    hour: int = Field(ge=0, le=23)
    scale: float = Field(ge=0)
    util_peak_max: float | None
    top_address: str | None


class LoadResult(BaseModel):
    """Everything the load engine produces for one scenario.

    Attributes:
        routing: Demand, flows, edges and unserved demand.
        utilisation: Demand against capacity per pair.
        bottlenecks: Assessable pairs ranked by peak utilisation.
        division: Operations per second per action and resource.
        usage: Monthly usage per address for the estimate engine.
        trace: Every trace node, by id.
        diagnostics: Warnings from validation against the graph and from routing.
        requests: What one request of each action does, step by step, for actions that have
            a ``request``.
        handoffs: Work the actions hand to each other, in the order it moves.
        places: The cloud and region of what the load uses, when it is in more than one.
        platforms: What moves between platforms in a month and what it costs, filled by the
            evaluator once the estimate is known.
        time_of_day: Hourly series, when the inputs or the definitions carry a time profile.
        latency: How long each action takes at average and at peak load, queueing included
            (see :mod:`stackweight.timeline.steady`).
        limits: Every limit the load meets, the one that is full first at the top.
        hop_shares: Shares of relations' hops that come from the code's balancers.
        balancing: How the requests of each group behind a balancer reach its instances.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    routing: RoutingResult
    utilisation: list[Utilisation]
    bottlenecks: list[Bottleneck]
    division: DivisionMatrix
    usage: dict[str, dict[str, float]]
    trace: dict[str, TraceNode]
    diagnostics: list[Diagnostic]
    requests: list[RequestTrace] = []
    handoffs: list[HandOffTrace] = []
    places: dict[str, tuple[str, str]] = {}
    platforms: list[PlatformTraffic] = []
    time_of_day: list[TimeOfDayPoint] | None = None
    latency: list[ActionLatency] = []
    limits: list[LimitUse] = []
    hop_shares: list[HopShare] = []
    balancing: list[HandedOut] = []

    def usage_map(self) -> UsageMap:
        """Return ``usage`` typed as the estimate engine's usage map."""
        return {address: dict(keys) for address, keys in self.usage.items()}


def time_of_day(
    utils: Sequence[Utilisation], profile: Sequence[float], steady: Collection[str] = ()
) -> list[TimeOfDayPoint]:
    """Return the highest utilisation at each hour, from average demand x the hour's multiplier.

    The ``steady`` actions are the same at every hour.
    """

    def calm(u: Utilisation) -> float:
        whole = u.demand.per_s_avg
        kept = sum(u.demand.by_action.get(action, 0.0) for action in steady)
        return kept / whole if whole > 0 else 0.0

    calms = {id(u): calm(u) for u in utils} if steady else {}
    points: list[TimeOfDayPoint] = []
    for hour, scale in enumerate(profile):
        best: tuple[float, str] | None = None
        for u in utils:
            if u.capacity is None or u.util_avg is None:
                continue
            kept = calms.get(id(u), 0.0)
            value = u.util_avg * (kept + (1 - kept) * scale)
            if best is None or value > best[0] or (value == best[0] and u.address < best[1]):
                best = (value, u.address)
        points.append(
            TimeOfDayPoint(
                hour=hour,
                scale=scale,
                util_peak_max=best[0] if best else None,
                top_address=best[1] if best else None,
            )
        )
    return points


class LoadEngine:
    """Evaluates the load of a stack graph under a definition set.

    Args:
        catalog: Supplies usage mappings.
        benchmarks: Where capacities come from.
        prices: Used for published instance sizes in capacity formulas.
    """

    def __init__(self, catalog: Catalog, benchmarks: BenchmarkSource, prices: PriceSource) -> None:
        """Keep the collaborators; the engine holds no other state."""
        self._catalog = catalog
        self._benchmarks: BenchmarkSource = DeclaredLimits(PodLimits(benchmarks))
        self._prices = prices

    @property
    def benchmarks(self) -> BenchmarkSource:
        """Where capacities come from."""
        return self._benchmarks

    def action_rates(self, defs: CompiledDefinitions, inputs: LoadInputs) -> dict[str, float]:
        """Return each action's events per second at average load, without a trace."""
        trace = TraceStore()
        drivers = resolve_drivers(defs, inputs, trace)
        return {name: rate for name, (rate, _) in action_rates(defs, drivers, trace).items()}

    def basis(
        self,
        graph: StackGraph,
        defs: CompiledDefinitions,
        inputs: LoadInputs,
        excluded: frozenset[str],
    ) -> LoadBasis:
        """Route each action alone at one event per second (see :class:`LoadBasis`).

        Routing is linear in the action rates, so the load at any rates is a weighted sum
        of these; a sweep routes once per action instead of once per point.
        """
        trace = TraceStore()
        peak = resolve_peak_factor(defs, inputs)
        sizes = self.sizes(graph, defs, inputs, excluded)
        first = at_start(sizes)
        unit = trace.add("one event per second", 1.0, "events/s")
        steady = steady_actions(defs, inputs)
        routings = {
            action: Router().route(
                defs, {action: (1.0, unit)}, graph, excluded, peak, trace, steady
            )
            for action in sorted(defs.rates)
        }
        return LoadBasis.build(
            {
                action: (
                    routed,
                    utilisation(routed, graph, self._benchmarks, self._prices, trace, first),
                    usage_from_load(routed, graph, self._catalog),
                )
                for action, routed in routings.items()
            },
            sizes,
        )

    def route(
        self,
        graph: StackGraph,
        defs: CompiledDefinitions,
        inputs: LoadInputs,
        excluded: frozenset[str],
        trace: TraceStore,
        clusters: ClusterRows | None = None,
        sizes: Sizes | None = None,
    ) -> tuple[RoutingResult, list[Utilisation]]:
        """Run drivers, routing and utilisation once, adding nodes to ``trace``.

        ``clusters`` is :meth:`clusters` and ``sizes`` :meth:`sizes` of the same graph, kept by
        callers that route more than once.
        """
        drivers = resolve_drivers(defs, inputs, trace)
        rates = action_rates(defs, drivers, trace)
        peak = resolve_peak_factor(defs, inputs)
        steady = steady_actions(defs, inputs)
        routed = Router().route(defs, rates, graph, excluded, peak, trace, steady)
        if sizes is None:
            sizes = self.sizes(graph, defs, inputs, excluded, routed)
        rows = clusters or self.clusters(graph, excluded)
        usage = self._usage(graph, defs, routed) if rows else {}
        calm = self.steady_usage(graph, defs, inputs, excluded) if rows else {}
        return routed, self._utils(graph, routed, trace, sizes, rows, usage, peak, calm)

    def _usage(
        self, graph: StackGraph, defs: CompiledDefinitions, routed: RoutingResult
    ) -> dict[str, dict[str, float]]:
        return with_definition_usage(usage_from_load(routed, graph, self._catalog), defs, graph)

    def steady_usage(
        self,
        graph: StackGraph,
        defs: CompiledDefinitions,
        inputs: LoadInputs,
        excluded: frozenset[str],
    ) -> dict[str, dict[str, float]]:
        """Return the part of the usage that is the same at the peak, for what follows the load."""
        steady = steady_actions(defs, inputs)
        if not steady:
            return {}
        trace = TraceStore()
        rates = action_rates(defs, resolve_drivers(defs, inputs, trace), trace)
        calm = {a: (rate if a in steady else 0.0, node) for a, (rate, node) in rates.items()}
        routed = Router().route(defs, calm, graph, excluded, 1.0, trace, steady)
        return usage_from_load(routed, graph, self._catalog)

    def _utils(
        self,
        graph: StackGraph,
        routed: RoutingResult,
        trace: TraceStore,
        sizes: Sizes,
        rows: ClusterRows,
        usage: Mapping[str, Mapping[str, float]],
        peak: float,
        steady: Mapping[str, Mapping[str, float]],
    ) -> list[Utilisation]:
        """Compare routed demand with the capacities, the clusters' own rows included."""
        utils = utilisation(routed, graph, self._benchmarks, self._prices, trace, sizes)
        return rows.added(utils, routed, usage, peak, trace, steady) if rows else utils

    def sizes(
        self,
        graph: StackGraph,
        defs: CompiledDefinitions,
        inputs: LoadInputs,
        excluded: frozenset[str],
        routed: RoutingResult | None = None,
    ) -> Sizes:
        """Return the capacities the load model gives the machines and groups that have work.

        They depend on the load only by the instances that scaling adds for it.
        """
        model = self.model(graph, defs, inputs, excluded, routed=routed)
        return sizes_of(model, *self._settled(model, self._staying(defs, inputs), {}, {}))

    def _routed(
        self,
        graph: StackGraph,
        defs: CompiledDefinitions,
        inputs: LoadInputs,
        excluded: frozenset[str],
        trace: TraceStore | None = None,
    ) -> RoutingResult:
        trace = trace if trace is not None else TraceStore()
        rates = action_rates(defs, resolve_drivers(defs, inputs, trace), trace)
        peak, steady = resolve_peak_factor(defs, inputs), steady_actions(defs, inputs)
        return Router().route(defs, rates, graph, excluded, peak, trace, steady)

    def clusters(self, graph: StackGraph, excluded: frozenset[str]) -> ClusterRows:
        """Return what tells how close the graph's Kubernetes clusters are to their limits."""
        return ClusterRows(graph, self._prices, excluded)

    def model(
        self,
        graph: StackGraph,
        defs: CompiledDefinitions,
        inputs: LoadInputs,
        excluded: frozenset[str],
        *,
        routed: RoutingResult | None = None,
        empty_cache: bool = False,
        stored: Mapping[str, float] | None = None,
    ) -> LoadModel:
        """Return the queueing model of the load (see :mod:`stackweight.timeline.model`).

        Args:
            graph: The stack graph after the scenario is applied.
            defs: The compiled definitions.
            inputs: Driver values, peak factor and scale.
            excluded: Addresses switched off in the scenario.
            routed: The routed load at these inputs, when it is already known.
            empty_cache: Also work out what the load is while caches are empty.
            stored: Bytes each address stores.
        """
        if routed is None:
            routed = self._routed(graph, defs, inputs, excluded)
        cold: RoutingResult | None = None
        if empty_cache:
            colder = with_empty_cache(defs)
            if colder is not None:
                cold = self._routed(graph, colder, inputs, excluded)
        rates = self.action_rates(defs, inputs)
        return build_model(
            graph, defs, routed, rates, self._benchmarks, self._prices, cold=cold, stored=stored
        )

    def evaluate(
        self,
        graph: StackGraph,
        defs: CompiledDefinitions,
        inputs: LoadInputs,
        excluded: frozenset[str],
        *,
        with_saturation: bool = True,
        on_step: StepCallback | None = None,
    ) -> LoadResult:
        """Evaluate the load; see the module docstring.

        Args:
            graph: The stack graph after the scenario is applied.
            defs: The compiled definitions.
            inputs: Driver values, peak factor, scale and time profile.
            excluded: Addresses switched off in the scenario.
            with_saturation: Whether to search for each bottleneck's saturation scale.
            on_step: Called with ``(stage, done, total)`` for the ``load`` and
                ``saturation`` stages, for progress reports.

        Returns:
            The load result.
        """
        trace = TraceStore()
        if on_step is not None:
            on_step("load", 0, 1)
        clusters = self.clusters(graph, excluded)
        peak = resolve_peak_factor(defs, inputs)
        routed = self._routed(graph, defs, inputs, excluded, trace)
        usage = self._usage(graph, defs, routed)
        model = self.model(graph, defs, inputs, excluded, routed=routed, stored=stored_bytes(usage))
        staying = self._staying(defs, inputs)
        calm = self.steady_usage(graph, defs, inputs, excluded) if clusters else {}
        pods = clusters.pods(usage, 1.0, calm), clusters.pods(usage, peak, calm)
        settled = self._settled(model, staying, *pods)
        sizes = sizes_of(model, *settled)
        utils = self._utils(graph, routed, trace, sizes, clusters, usage, peak, calm)
        if on_step is not None:
            on_step("load", 1, 1)
        left = {pair: size.most / size.peak for pair, size in sizes.items()}
        ranked = rank_bottlenecks(utils, left)
        if with_saturation:

            def at_scale(scale: float) -> list[Utilisation]:
                scaled = inputs.model_copy(update={"scale": inputs.scale * scale})
                return self.route(graph, defs, scaled, excluded, TraceStore(), clusters, sizes)[1]

            def on_pair(done: int, total: int) -> None:
                if on_step is not None:
                    on_step("saturation", done, total)

            scales = saturation_scales(
                at_scale, utils, on_pair=on_pair if on_step is not None else None
            )
            grown = {
                pair: (scale * left.get(pair, 1.0), method)
                for pair, (scale, method) in scales.items()
            }
            ranked = fill_saturation(ranked, grown)
        diagnostics = [
            *validate_against_graph(defs, graph),
            *unread_usage(defs, graph, self._catalog),
        ]
        diagnostics += [d for d in routed.diagnostics if d not in diagnostics]
        profile = inputs.time_profile or defs.doc.time_profile
        latency, limits = self._waits(model, staying, *settled)
        rates = self.action_rates(defs, inputs)
        return LoadResult(
            routing=routed,
            utilisation=utils,
            bottlenecks=ranked,
            division=division_matrix(routed),
            usage=usage,
            trace=trace.to_json(),
            diagnostics=diagnostics,
            requests=request_traces(defs, rates, graph),
            handoffs=handoff_traces(defs, rates, graph),
            time_of_day=time_of_day(utils, profile, routed.steady) if profile is not None else None,
            latency=latency,
            limits=limits,
            hop_shares=hop_shares(defs),
            balancing=handed_out(model),
        )

    def _staying(self, defs: CompiledDefinitions, inputs: LoadInputs) -> Staying:
        """Return what of the load stays at the peak, and when the users grow."""
        twice = inputs.model_copy(update={"scale": inputs.scale * 2})
        return Staying(
            peak=resolve_peak_factor(defs, inputs),
            steady=steady_actions(defs, inputs),
            follows=growth(self.action_rates(defs, inputs), self.action_rates(defs, twice)),
        )

    @staticmethod
    def _settled(
        model: LoadModel,
        staying: Staying,
        usual_pods: Mapping[str, float],
        most_pods: Mapping[str, float],
    ) -> tuple[Settled, Settled]:
        """Return the steady state at average and at peak load, each with the instances it has then.

        A pod autoscaler sets the number of pods whatever the manifest says: ``usual_pods`` and
        ``most_pods`` have it by workload, as the cluster's nodes were counted for them. Every other
        group gets what its own scaling adds.
        """
        for pool in model.pools:
            pool.instances = _running(pool, usual_pods)
        at_peak = [_running(pool, most_pods) for pool in model.pools]
        known = {p for p, pool in enumerate(model.pools) if most_pods.keys() >= set(pool.members)}
        average = [a.rate for a in model.actions]
        low = settled_with_scaling(model, average, fixed=known)
        if staying.peak == 1:
            return low, low
        return low, settled_with_scaling(model, _peak_rates(model, staying), at_peak, known)

    @staticmethod
    def _waits(
        model: LoadModel, staying: Staying, low: Settled, high: Settled
    ) -> tuple[list[ActionLatency], list[LimitUse]]:
        """Return the response times and the limits at average and peak load."""
        average = [a.rate for a in model.actions]
        latency = steady_latency(model, average, "average", low)
        latency += steady_latency(model, _peak_rates(model, staying), "peak", high)
        return latency, limits_at(model, low, high, staying)


def _peak_rates(model: LoadModel, staying: Staying) -> list[float]:
    return [a.rate * staying.at_peak(a.name) for a in model.actions]


def _running(pool: Pool, pods: Mapping[str, float]) -> float:
    if not all(address in pods for address in pool.members):
        return pool.instances
    return math.fsum(pods[address] for address in pool.members)


def stored_bytes(usage: Mapping[str, Mapping[str, float]]) -> dict[str, float]:
    """Return the bytes each address stores, from its usage figures."""
    return {a: keys["stored_bytes"] for a, keys in usage.items() if "stored_bytes" in keys}
