"""The evaluator facade: one scenario's load and estimate (design section 11).

:meth:`Evaluator.evaluate` applies the scenario, runs the load engine when definitions are
given, estimates the cost with the usage and data flows the load produced (figures entered
by hand replace the load's figure for the same address and key), fills the
division matrix's monthly cost from the line items, and computes the sweep (utilisation and
total cost at each driver scale). Saturation scales are found by the load engine.

:func:`input_hash` identifies an evaluation's inputs, so a server can cache results.
:func:`evaluation_json` is the canonical JSON of an evaluation, without its wall time.
"""

from __future__ import annotations

import hashlib
import json
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from decimal import Decimal

from pydantic import BaseModel, ConfigDict

from stackweight.access.load_paths import load_path_checks
from stackweight.access.model import PathCheck
from stackweight.benchmarks.source import BenchmarkSource
from stackweight.catalog import Catalog
from stackweight.estimate.derived import UsageContext, derive_usage
from stackweight.estimate.engine import EstimateEngine
from stackweight.estimate.memo import PricingMemo
from stackweight.estimate.model import Estimate, LineItem, UsageMap
from stackweight.estimate.platform_traffic import platform_traffic
from stackweight.graph.build import StackGraph
from stackweight.history.system import aliases, live_stack, short_names
from stackweight.kubernetes.fitting import Fitter
from stackweight.load.capacity import Utilisation
from stackweight.load.definitions import CompiledDefinitions
from stackweight.load.division import (
    cost_weights,
    definition_usage,
    division_costs,
    usage_from_load,
    with_definition_usage,
)
from stackweight.load.drivers import resolve_peak_factor
from stackweight.load.engine import LoadEngine, LoadResult, stored_bytes
from stackweight.load.fitting import fitted, places
from stackweight.load.joined import joined_load
from stackweight.load.parts import with_part_shapes
from stackweight.load.rename import rename_targets
from stackweight.load.requests import request_costs
from stackweight.load.sweep import Sweep, run_sweep, sweep_scales
from stackweight.load.targets import resolve_target
from stackweight.load.trace import TraceStore
from stackweight.load.upsize import (
    DEFAULT_TARGET,
    ClassSuggestion,
    class_attribute,
    listed_classes,
    suggest_class,
)
from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.resource import Resource
from stackweight.models.values import Unknown
from stackweight.pricing.missing import MissingPrices, missing_prices
from stackweight.pricing.source import PriceSource
from stackweight.progress import ProgressCallback, ProgressStage, StageReporter
from stackweight.scenario.apply import apply_scenario
from stackweight.scenario.costing import RunCosting, with_requests
from stackweight.scenario.model import Scenario, ScenarioError
from stackweight.timeline.at_rest import scales_of
from stackweight.timeline.nodes import with_nodes
from stackweight.timeline.play import busiest, play_profile
from stackweight.timeline.profiles import ProfileError
from stackweight.timeline.result import Timeline
from stackweight.timeline.scales import Scales
from stackweight.timeline.schema import RuntimeDef
from stackweight.timeline.unused_values import with_unused_values

__all__ = [
    "Evaluation",
    "Evaluator",
    "Measure",
    "cost_by_address",
    "evaluation_json",
    "input_hash",
    "load_json",
    "merge_usage",
    "usage_context",
]


class Evaluation(BaseModel):
    """The result of evaluating one scenario.

    Attributes:
        estimate: The cost estimate.
        load: The load result; None when no definitions were given.
        sweep: Utilisation and cost across driver scales; None when not asked for or when
            there is no load.
        timeline: The load over time, when the scenario or the definitions have a
            ``load_profile`` (see :mod:`stackweight.timeline`).
        access: Whether the stack's rules allow each step the load takes, for the steps some
            rule decides (see :mod:`stackweight.access.load_paths`).
        scaling: Every part that can scale, with its bounds and what makes its count change.
        input_hash: :func:`input_hash` of the inputs.
        duration_ms: Wall time of the evaluation.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    estimate: Estimate
    load: LoadResult | None
    sweep: Sweep | None
    timeline: Timeline | None = None
    access: list[PathCheck] = []
    scaling: list[Scales] = []
    input_hash: str
    duration_ms: int


def input_hash(
    stack: ParsedStack,
    scenario: Scenario,
    definitions_source: str | None,
    snapshot_ids: Mapping[str, str],
    usage: UsageMap | None = None,
) -> str:
    """Return the SHA-256 (hex) of the canonical JSON of every evaluation input.

    Usage entered by hand and a load profile are part of the inputs only when there are some,
    so evaluations without them keep the same hash.
    """
    settings = scenario.model_dump(mode="json")
    if scenario.load_inputs.load_profile is None:
        settings["load_inputs"].pop("load_profile")
    payload: dict[str, object] = {
        "stack": json.loads(stack.to_canonical_json()),
        "scenario": settings,
        "definitions": definitions_source,
        "snapshots": dict(sorted(snapshot_ids.items())),
    }
    if usage:
        payload["usage"] = usage
    text = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def evaluation_json(evaluation: Evaluation) -> str:
    """Return the evaluation as JSON with sorted keys, two-space indents and a final newline.

    ``duration_ms`` is left out, so the same inputs and price snapshots give the same text,
    byte for byte.
    """
    data = evaluation.model_dump(mode="json", exclude={"duration_ms"})
    return json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def load_json(evaluation: Evaluation) -> str:
    """Return the response times, the limits and the simulated profile as JSON."""
    load, timeline = evaluation.load, evaluation.timeline
    data = {
        "latency": [e.model_dump(mode="json") for e in load.latency] if load is not None else [],
        "limits": [u.model_dump(mode="json") for u in load.limits] if load is not None else [],
        "timeline": timeline.model_dump(mode="json") if timeline is not None else None,
    }
    return json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def merge_usage(
    from_load: Mapping[str, Mapping[str, float | Unknown]], by_hand: UsageMap | None
) -> UsageMap:
    """Return ``from_load`` with the figures in ``by_hand`` added or replacing its own."""
    merged = {address: dict(keys) for address, keys in from_load.items()}
    for address, keys in (by_hand or {}).items():
        merged.setdefault(address, {}).update(keys)
    return merged


def _by_hand(scenario: Scenario, usage: UsageMap | None) -> UsageMap | None:
    """Return the figures entered by hand: the scenario's win over the others."""
    if not scenario.usage:
        return usage
    return merge_usage(
        merge_usage(usage or {}, None), {a: {**k} for a, k in scenario.usage.items()}
    )


def usage_context(
    scenario: Scenario,
    definitions: CompiledDefinitions | None,
    graph: StackGraph | None = None,
    by_hand: UsageMap | None = None,
) -> UsageContext:
    """Return the settings for derived usage: the scenario's, else the definitions'.

    Figures from the definitions' ``usage`` and entered by hand are fixed: they do not
    follow the load hour by hour.
    """
    inputs = scenario.load_inputs
    viewers = inputs.viewers
    profile = inputs.time_profile
    fixed: set[tuple[str, str]] = {(a, k) for a, keys in (by_hand or {}).items() for k in keys}
    if definitions is not None:
        viewers = viewers if viewers is not None else definitions.doc.viewers
        profile = profile if profile is not None else definitions.doc.time_profile
        if graph is not None:
            found = definition_usage(definitions, graph)
            fixed |= {(a, k) for a, keys in found.items() for k in keys}
    return UsageContext(
        month=inputs.month or 1,
        viewers=viewers,
        time_profile=tuple(profile) if profile is not None else None,
        fixed=frozenset(fixed),
    )


# Rough share of the run time per stage, measured on the 500-resource synthetic stack: one
# sweep point (a routing and a pricing pass) is the unit.
_WEIGHT_SCENARIO = 0.3
_WEIGHT_LOAD = 0.5
_WEIGHT_SATURATION = 0.2
_WEIGHT_PRICING = 0.5
_WEIGHT_SWEEP_POINT = 1.0


def _weights(*, load: bool, saturation: bool, sweep_points: int) -> dict[ProgressStage, float]:
    weights: dict[ProgressStage, float] = {"scenario": _WEIGHT_SCENARIO}
    if load:
        weights["load"] = _WEIGHT_LOAD
        if saturation:
            weights["saturation"] = _WEIGHT_SATURATION
    weights["pricing"] = _WEIGHT_PRICING
    if sweep_points:
        weights["sweep"] = _WEIGHT_SWEEP_POINT * sweep_points
    return weights


def cost_by_address(items: Sequence[LineItem]) -> dict[str, Decimal]:
    """Return the monthly cost of priced line items per address."""
    out: dict[str, Decimal] = {}
    for item in items:
        if item.monthly_usd is not None:
            out[item.address] = out.get(item.address, Decimal(0)) + item.monthly_usd
    return out


@dataclass(frozen=True, slots=True)
class Measure:
    """What :meth:`Evaluator.measure` found: the parts of an evaluation that totals need."""

    graph: StackGraph
    estimate: Estimate
    load: LoadResult | None
    runtime: Sequence[RuntimeDef] = ()
    excluded: frozenset[str] = frozenset()


class Evaluator:
    """Evaluates scenarios: load engine, then estimate engine.

    Args:
        catalog: Cost models, usage mappings and graph rules.
        prices: Where prices and instance sizes come from.
        benchmarks: Where capacities come from.
    """

    def __init__(self, catalog: Catalog, prices: PriceSource, benchmarks: BenchmarkSource) -> None:
        """Create the engines; the evaluator holds no other state."""
        self._catalog = catalog
        self._prices = prices
        self._load = LoadEngine(catalog, benchmarks, prices)
        self._estimate = EstimateEngine(catalog, prices)

    def evaluate(
        self,
        stack: ParsedStack,
        scenario: Scenario,
        definitions: CompiledDefinitions | None,
        *,
        with_sweep: bool = True,
        with_saturation: bool = True,
        usage: UsageMap | None = None,
        progress: ProgressCallback | None = None,
        on_partial_sweep: Callable[[Sweep], None] | None = None,
        with_timeline: bool = True,
    ) -> Evaluation:
        """Evaluate ``scenario`` on ``stack``.

        Args:
            stack: The parsed stack.
            scenario: The scenario to apply.
            definitions: The compiled load definitions, or None for a cost-only evaluation.
            with_sweep: Whether to compute the sweep.
            with_saturation: Whether to search for saturation scales.
            usage: Monthly usage figures entered by hand, per address and usage key. They
                replace the load engine's figure for the same key, at every sweep scale.
            progress: Called after each step with the stage, the steps done and the fraction
                of the whole evaluation done (see :mod:`stackweight.progress`). It must be
                cheap; wrap it in :class:`~stackweight.progress.Throttle` for a display.
            on_partial_sweep: Called once with the sweep's first, coarse points (both ends,
                the middle and two between) while the rest are computed, so a display can
                draw the whole range early.
            with_timeline: Whether to simulate the load profile, when there is one.

        Returns:
            The evaluation.

        Raises:
            ScenarioError: When the scenario does not fit the stack.
        """
        started = time.perf_counter()
        scales = sweep_scales() if with_sweep and definitions is not None else []
        step = (
            StageReporter(
                progress,
                _weights(
                    load=definitions is not None,
                    saturation=with_saturation,
                    sweep_points=len(scales),
                ),
            ).step
            if progress is not None
            else None
        )
        if step is not None:
            step("scenario", 0, 1)
        source = definitions.source if definitions is not None else None
        whole = stack
        usage = _by_hand(scenario, usage)
        stack, definitions = _live(stack, definitions)
        services = definitions.doc.services if definitions is not None else None
        graph, excluded = apply_scenario(stack, scenario, self._catalog, services)
        definitions = fitted(definitions, graph) if definitions is not None else None
        if step is not None:
            step("scenario", 1, 1)
        load: LoadResult | None = None
        if definitions is not None:
            load = self._load.evaluate(
                graph,
                definitions,
                scenario.load_inputs,
                excluded,
                with_saturation=with_saturation,
                on_step=step,
            )
        context = with_requests(
            self._context(scenario, definitions, graph, excluded, usage),
            self._load.action_rates(definitions, scenario.load_inputs) if definitions else {},
        )
        memo = PricingMemo()  # for this evaluation only: its graph and prices do not change
        estimate = self._estimate.estimate(
            graph,
            merge_usage(load.usage_map() if load is not None else {}, usage),
            scenario.pricing,
            load.routing.flows if load is not None else (),
            excluded,
            on_resource=_stage(step, "pricing"),
            memo=memo,
            context=context,
        )
        sweep: Sweep | None = None
        timeline: Timeline | None = None
        if load is not None and definitions is not None:
            if with_timeline:
                timeline = self._timeline(
                    graph, definitions, scenario, excluded, usage, context, estimate, load, memo
                )
                if timeline is not None:
                    timeline = with_unused_values(timeline, stack.environments)
            costs: dict[str, list[tuple[Decimal, Mapping[str, float]]]] = {}
            for item in estimate.line_items:
                if item.monthly_usd is not None:
                    owner = graph.resources.get(item.address)
                    weights = (
                        cost_weights(item, owner.type, load.routing, self._catalog)
                        if owner is not None
                        else {}
                    )
                    costs.setdefault(item.address, []).append((item.monthly_usd, weights))
            division = division_costs(load.division, costs)
            unpriced = {i.address for i in estimate.line_items if not i.priced}
            requests = request_costs(load.requests, division, load.routing, unpriced)
            providers = {a: r.provider for a, r in graph.resources.items()}
            platforms = platform_traffic(load.routing.flows, estimate.line_items, providers)
            used = {address for address, _ in load.routing.op_rates}
            load = load.model_copy(
                update={
                    "division": division,
                    "requests": requests,
                    "platforms": platforms,
                    "places": places(definitions, graph, used),
                }
            )
            if scales:
                sweep = self._sweep(
                    graph,
                    definitions,
                    scenario,
                    excluded,
                    usage,
                    memo,
                    context,
                    scales,
                    _stage(step, "sweep"),
                    on_partial_sweep,
                )
        if load is not None and definitions is not None:
            load = joined_load(load, definitions)
        digest = input_hash(whole, scenario, source, estimate.snapshot_ids, usage)
        return Evaluation(
            estimate=estimate,
            load=load,
            sweep=sweep,
            timeline=timeline,
            access=load_path_checks(graph, load.routing.hops) if load is not None else [],
            scaling=self.scaling(
                Measure(
                    graph,
                    estimate,
                    load,
                    definitions.doc.runtime if definitions is not None else (),
                    excluded,
                )
            ),
            input_hash=digest,
            duration_ms=round((time.perf_counter() - started) * 1000),
        )

    def measure(
        self,
        stack: ParsedStack,
        scenario: Scenario,
        definitions: CompiledDefinitions | None,
        *,
        usage: UsageMap | None = None,
        memo_for: Callable[[StackGraph], PricingMemo] | None = None,
    ) -> Measure:
        """Return the costs and the load only, for comparing many versions of one stack.

        The totals, line items and limits are those :meth:`evaluate` gives; offers, the sweep,
        saturation, the simulation and the access checks are left out.

        Args:
            stack: The parsed stack.
            scenario: The scenario to apply.
            definitions: The compiled load definitions, if any.
            usage: Monthly usage figures entered by hand.
            memo_for: Returns the priced parts of an earlier measure that still hold for the
                graph it is given.

        Raises:
            ScenarioError: When the scenario does not fit the stack.
        """
        usage = _by_hand(scenario, usage)
        stack, definitions = _live(stack, definitions)
        services = definitions.doc.services if definitions is not None else None
        graph, excluded = apply_scenario(stack, scenario, self._catalog, services)
        load: LoadResult | None = None
        if definitions is not None:
            definitions = fitted(definitions, graph)
            load = self._load.evaluate(
                graph, definitions, scenario.load_inputs, excluded, with_saturation=False
            )
            joined = joined_load(load, definitions)
        else:
            joined = None
        estimate = self._estimate.estimate(
            graph,
            merge_usage(load.usage_map() if load is not None else {}, usage),
            scenario.pricing,
            load.routing.flows if load is not None else (),
            excluded,
            memo=memo_for(graph) if memo_for is not None else None,
            context=with_requests(
                self._context(scenario, definitions, graph, excluded, usage),
                self._load.action_rates(definitions, scenario.load_inputs) if definitions else {},
            ),
            offers=False,
        )
        runtime = definitions.doc.runtime if definitions is not None else ()
        return Measure(graph, estimate, joined, runtime, excluded)

    def scaling(self, found: Measure) -> list[Scales]:
        """Return how the parts of a measured system scale."""
        return scales_of(
            found.graph,
            self._prices,
            runtime=found.runtime,
            clusters=found.estimate.clusters,
            items=found.estimate.line_items,
            excluded=found.excluded,
        )

    @property
    def catalog(self) -> Catalog:
        """The catalog it prices with."""
        return self._catalog

    def missing_prices(self, reasons: Iterable[tuple[str, str | None]]) -> list[MissingPrices]:
        """Return the services that these charges ask for and the price files do not hold.

        Args:
            reasons: The provider of each charge without a price, and the reason it has none.
        """
        return missing_prices(reasons, self._prices)

    def suggest_class(
        self,
        stack: ParsedStack,
        scenario: Scenario,
        definitions: CompiledDefinitions,
        address: str,
        *,
        dimension: str | None = None,
        target: float = DEFAULT_TARGET,
        usage: UsageMap | None = None,
    ) -> ClassSuggestion:
        """Suggest a bigger instance class for ``address`` under ``scenario``.

        See :mod:`stackweight.load.upsize`. Class names are read from the price source when
        it can list them, and from the benchmark entries.

        Raises:
            ScenarioError: When the scenario does not fit the stack or ``address`` is not in
                its graph.
        """
        usage = _by_hand(scenario, usage)
        stack, named = _live(stack, definitions)
        definitions = named or definitions
        graph, excluded = apply_scenario(stack, scenario, self._catalog, definitions.doc.services)
        definitions = fitted(definitions, graph)
        resource = graph.resources.get(address)
        if resource is None:
            msg = f"no resource at {address}"
            raise ScenarioError(msg)
        routed, utils = self._load.route(
            graph, definitions, scenario.load_inputs, excluded, TraceStore()
        )
        loaded = with_definition_usage(
            usage_from_load(routed, graph, self._catalog), definitions, graph
        )
        merged = derive_usage(
            graph,
            merge_usage({a: dict(k) for a, k in loaded.items()}, usage),
            usage_context(scenario, definitions, graph, usage),
        ).usage
        mine = [u for u in utils if u.address == address]
        return self._suggest(graph, merged, PricingMemo(), address, mine, target, dimension)

    def _suggest(
        self,
        graph: StackGraph,
        usage: UsageMap,
        memo: PricingMemo,
        address: str,
        utils: Sequence[Utilisation],
        target: float,
        dimension: str | None = None,
    ) -> ClassSuggestion:
        """Compare the classes ``address`` could have under the utilisation given."""
        resource = graph.resources[address]
        region = graph.region_of(address)
        found = class_attribute(resource)
        listed = (
            listed_classes(self._catalog, self._prices, resource, found[0], region)
            if found is not None
            else []
        )

        def price_of(candidate: Resource) -> tuple[Decimal | None, str | None]:
            _, monthly, reason = self._estimate.resource_cost(candidate, graph, usage, memo)
            return monthly, reason

        return suggest_class(
            resource,
            region,
            utils,
            listed,
            self._load.benchmarks,
            self._prices,
            price_of,
            dimension=dimension,
            target=target,
        )

    def _timeline(
        self,
        graph: StackGraph,
        definitions: CompiledDefinitions,
        scenario: Scenario,
        excluded: frozenset[str],
        by_hand: UsageMap | None,
        context: UsageContext,
        estimate: Estimate,
        load: LoadResult,
        memo: PricingMemo,
    ) -> Timeline | None:
        """Simulate the load profile, when there is one.

        Raises:
            ScenarioError: When the profile cannot be applied to this load.
        """
        inputs, doc = scenario.load_inputs, definitions.doc
        profile = inputs.load_profile or doc.load_profile
        if profile is None:
            return None
        for name in sorted(profile.per_action.keys() - definitions.original.actions.keys()):
            if name in doc.actions:
                continue
            msg = f"load_profile.per_action.{name}: no action named {name!r}"
            raise ScenarioError(msg)
        profile = with_part_shapes(profile, definitions.fit.routes)
        model = self._load.model(
            graph,
            definitions,
            inputs,
            excluded,
            routed=load.routing,
            empty_cache=profile.cold_cache is not None,
            stored=stored_bytes(load.usage),
        )
        base = derive_usage(graph, merge_usage(load.usage_map(), by_hand), context).usage
        fitter = Fitter(graph, self._prices, excluded) if model.actions else None
        costing = RunCosting(
            self._catalog,
            self._estimate,
            graph,
            definitions,
            scenario,
            excluded,
            lambda usage: merge_usage(usage, by_hand),
            context,
            estimate,
            load.utilisation,
            lambda address, utils, target: self._suggest(graph, base, memo, address, utils, target),
            memo,
        )
        hours = inputs.time_profile or doc.time_profile
        peak_factor = resolve_peak_factor(definitions, inputs)
        try:
            if fitter is not None and fitter.clusters:
                highest = busiest(profile, model, hours, peak_factor)
                starts = {
                    address: entry.ready_after
                    for entry in doc.runtime
                    if entry.ready_after is not None
                    for address in resolve_target(entry.target, graph.resources)
                }
                model = with_nodes(model, fitter, base, highest, starts, context.steady)
            return play_profile(
                profile,
                model,
                graph.resources,
                hours=hours,
                peak_factor=peak_factor,
                costing=costing,
            )
        except ProfileError as exc:
            raise ScenarioError(str(exc)) from exc

    def _context(
        self,
        scenario: Scenario,
        definitions: CompiledDefinitions | None,
        graph: StackGraph,
        excluded: frozenset[str],
        by_hand: UsageMap | None,
    ) -> UsageContext:
        """Return the settings for derived usage, with what of the load is always there."""
        context = usage_context(scenario, definitions, graph, by_hand)
        if definitions is None:
            return context
        calm = self._load.steady_usage(graph, definitions, scenario.load_inputs, excluded)
        return replace(context, steady=calm)

    def _sweep(
        self,
        graph: StackGraph,
        definitions: CompiledDefinitions,
        scenario: Scenario,
        excluded: frozenset[str],
        by_hand: UsageMap | None,
        memo: PricingMemo,
        context: UsageContext,
        scales: Sequence[float],
        on_point: Callable[[int, int], None] | None,
        on_partial: Callable[[Sweep], None] | None = None,
    ) -> Sweep:
        """Utilisation and monthly cost at each scale.

        Each action is routed once (:meth:`LoadEngine.basis`); a point adds the actions up
        at its rates. Resources whose usage figures did not change between points are not
        priced again (:class:`~stackweight.estimate.memo.PricingMemo`).
        """
        inputs = scenario.load_inputs
        basis = self._load.basis(graph, definitions, inputs, excluded)
        clusters = self._load.clusters(graph, excluded)
        peak = resolve_peak_factor(definitions, inputs)

        def at(scale: float) -> tuple[Decimal | None, dict[str, float], int]:
            scaled = inputs.model_copy(update={"scale": inputs.scale * scale})
            rates = self._load.action_rates(definitions, scaled)
            peaks, usage, flows = basis.at(rates)
            usage = with_definition_usage(usage, definitions, graph)
            calm = self._load.steady_usage(graph, definitions, scaled, excluded)
            peaks |= clusters.peaks(usage, peak, peaks, calm)
            total, unpriced = self._estimate.total(
                graph,
                merge_usage(usage, by_hand),
                scenario.pricing,
                flows,
                excluded,
                memo,
                with_requests(replace(context, steady=calm), rates),
            )
            return total, peaks, unpriced

        return run_sweep(at, scales, on_point, on_partial)


def _live(
    stack: ParsedStack, definitions: CompiledDefinitions | None
) -> tuple[ParsedStack, CompiledDefinitions | None]:
    """Return the live system, and the definitions naming what is counted of each overlap."""
    if definitions is not None and len(stack.deployments) > 1:
        definitions = rename_targets(definitions, short_names(stack) | aliases(stack))
    return live_stack(stack), definitions


def _stage(
    step: Callable[[ProgressStage, int, int], None] | None, stage: ProgressStage
) -> Callable[[int, int], None] | None:
    """Bind ``step`` to one stage, or return None when there is no callback."""
    if step is None:
        return None

    def report(done: int, total: int) -> None:
        step(stage, done, total)

    return report
