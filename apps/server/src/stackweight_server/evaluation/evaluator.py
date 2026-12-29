"""The interface between the server and the evaluation engines.

The server calls a :class:`ScenarioEvaluator`. :class:`CoreScenarioEvaluator`, the default,
wraps the core evaluator facade (:class:`stackweight.scenario.evaluator.Evaluator`): load
engine with bottlenecks and saturation scales when the project has definitions, the estimate
with the usage the load produced, and the sweep. :class:`EstimateOnlyEvaluator` prices the
scenario without load figures; tests build fakes on it.

Everything an evaluation reads besides the stack and the scenario (the definition set source
and the project's own benchmark entries) travels in :class:`EvaluationInputs`, a plain value
that can be sent to another process.
"""

from __future__ import annotations

import functools
import hashlib
import json
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict

from stackweight.access import PathCheck
from stackweight.benchmarks.model import BenchmarkEntry
from stackweight.benchmarks.source import BenchmarkSource, LayeredBenchmarks, LibraryBenchmarks
from stackweight.catalog import Catalog
from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.model import Estimate, ResourceState
from stackweight.expr.errors import ExpressionError
from stackweight.history.copies import copy_definitions
from stackweight.history.model import Change
from stackweight.history.system import copy_stack
from stackweight.kubernetes.describe import OBJECT_TYPES
from stackweight.kubernetes.states import CHOICE_TYPE
from stackweight.load.definitions import CompiledDefinitions, DefinitionError, compile_definitions
from stackweight.load.engine import LoadResult
from stackweight.load.sweep import Sweep
from stackweight.load.upsize import DEFAULT_TARGET, ClassSuggestion
from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.regions import apply_default_regions
from stackweight.pricing.source import PriceSource
from stackweight.progress import ProgressCallback
from stackweight.scenario.evaluator import Evaluator
from stackweight.scenario.model import Scenario, ScenarioError
from stackweight.timeline.result import Timeline
from stackweight.timeline.scales import Scales
from stackweight.version import __version__
from stackweight_server.evaluation.progress import SweepSink
from stackweight_server.evaluation.scenario import ScenarioSpec, to_core_scenario
from stackweight_server.history import engine

UNKNOWN_TYPE = "unknown_type"
"""Reason given to resources whose type the catalog does not know."""

NO_DEFINITIONS = (
    "The project has no load definitions, so there are no load figures and usage-based costs "
    "are not priced."
)


NO_LOAD_FOR_CLASSES = (
    "The project has no load definitions, so there is no load to compare classes against."
)


MISFITS = (ScenarioError, DefinitionError, ExpressionError)
"""What the engines raise when a scenario, a definition and a stack do not fit together."""


class EvaluationInputError(Exception):
    """A stored scan, scenario or definition set cannot be evaluated."""


@dataclass(frozen=True, slots=True)
class EvaluationInputs:
    """What an evaluation reads besides the stack, the scenario and the prices.

    Attributes:
        definitions_source: The YAML of the definition set version in use, or ``None``.
        definition_set_version_id: That version's id, or ``None``.
        benchmarks: The project's own benchmark entries, layered over the library.
        default_regions: ``(provider, region)`` pairs from the project settings: the region
            a resource of that provider is priced in when the stack does not say.
        system: The project's decisions about its deployments, as canonical JSON; empty when
            it made none.
        snapshots: ``(provider, snapshot)`` pairs of the price lists to read; the active one
            answers for a provider that is not named.
        copy_name: The test or staging copy to evaluate instead of the live system, under the
            live system's load; empty for the live system.
    """

    definitions_source: str | None = None
    definition_set_version_id: uuid.UUID | None = None
    benchmarks: tuple[BenchmarkEntry, ...] = ()
    default_regions: tuple[tuple[str, str], ...] = ()
    system: str = ""
    snapshots: tuple[tuple[str, str], ...] = ()
    copy_name: str = ""


@dataclass(frozen=True, slots=True)
class RecordedVersion:
    """One version of a system, with what it was worked out with, for a comparison.

    Attributes:
        stack: The stack, with the project's decisions about its deployments applied.
        scenario: The scenario.
        adjustments: The pricing adjustments.
        inputs: The definitions, benchmarks and regions.
        snapshots: The price list used per provider; empty for the active ones.
        engine_id: The engine that computed ``output``.
        output: The evaluation stored with it, if there is one.
    """

    stack: ParsedStack
    scenario: ScenarioSpec
    adjustments: PricingAdjustments
    inputs: EvaluationInputs
    snapshots: tuple[tuple[str, str], ...] = ()
    engine_id: str | None = None
    output: EvaluationOutput | None = None


class EvaluationOutput(BaseModel):
    """What one evaluation produced.

    Attributes:
        estimate: The cost estimate.
        load: The load result (utilisation, bottlenecks with saturation scales, division,
            trace), or ``None`` without definitions.
        sweep: Utilisation and cost across driver scales, when requested and possible.
        timeline: The load over time, when the scenario or the definitions have a profile.
        access: Whether the stack's own rules allow each step the load takes, for the steps
            some rule decides.
        scaling: Every part that can scale, with its bounds and what makes its count change.
        notes: Plain-language notes on what the evaluation could not do.
    """

    model_config = ConfigDict(extra="forbid")

    estimate: Estimate
    load: LoadResult | None = None
    sweep: Sweep | None = None
    timeline: Timeline | None = None
    access: list[PathCheck] = []
    scaling: list[Scales] = []
    notes: list[str] = []


class ScenarioEvaluator(Protocol):
    """Evaluates a scenario on a parsed stack."""

    @property
    def engine_id(self) -> str:
        """Names the engine and its version; part of every input hash."""
        ...

    def can_sweep(self, inputs: EvaluationInputs) -> bool:
        """Whether ``with_sweep=True`` produces a sweep with these inputs."""
        ...

    def snapshot_ids(self, providers: Iterable[str]) -> dict[str, str]:
        """Return the price snapshot id that answers each provider's queries."""
        ...

    def evaluate(
        self,
        stack: ParsedStack,
        scenario: ScenarioSpec,
        adjustments: PricingAdjustments,
        inputs: EvaluationInputs,
        *,
        with_sweep: bool,
        progress: ProgressCallback | None = None,
    ) -> EvaluationOutput:
        """Evaluate ``scenario`` on ``stack``; ``progress`` gets the engine's reports."""
        ...

    def suggest_class(
        self,
        stack: ParsedStack,
        scenario: ScenarioSpec,
        adjustments: PricingAdjustments,
        inputs: EvaluationInputs,
        address: str,
        *,
        dimension: str | None,
        target: float,
    ) -> ClassSuggestion:
        """Suggest a bigger instance class for ``address`` under ``scenario``."""
        ...

    def explain(
        self,
        before: RecordedVersion,
        after: RecordedVersion,
        *,
        same_inputs: bool,
        progress: Callable[[int, int], None] | None = None,
    ) -> Change:
        """Return why two versions cost and hold different amounts."""
        ...


@functools.lru_cache(maxsize=32)
def compiled_definitions(source: str) -> CompiledDefinitions:
    """Compile a definition set, keeping the last few per process.

    Raises:
        EvaluationInputError: The stored source no longer compiles.
    """
    try:
        return compile_definitions(source)
    except DefinitionError as exc:
        raise EvaluationInputError(f"the definition set does not compile ({exc})") from exc


def _ignored_note(ignored: Sequence[str]) -> list[str]:
    if not ignored:
        return []
    shown = ", ".join(ignored[:10])
    more = f" and {len(ignored) - 10} more" if len(ignored) > 10 else ""
    return [f"Changes for addresses this scan does not hold were ignored: {shown}{more}."]


def _with_known_drivers(
    scenario: ScenarioSpec, definitions: CompiledDefinitions | None
) -> tuple[ScenarioSpec, list[str]]:
    """Drop the values of drivers that the load definition does not have, and note them.

    A stored scenario may name a driver that a later version of the definition renamed or
    removed, and the definitions page sends drivers that were not saved yet.
    """
    if definitions is None:
        return scenario, []
    given = scenario.load_inputs.driver_values
    stray = sorted(given.keys() - definitions.doc.drivers.keys())
    if not stray:
        return scenario, []
    kept = {name: value for name, value in given.items() if name not in stray}
    inputs = scenario.load_inputs.model_copy(update={"driver_values": kept})
    shown = ", ".join(stray[:10]) + (f" and {len(stray) - 10} more" if len(stray) > 10 else "")
    note = f"Values for drivers the load definition does not have were ignored: {shown}."
    return scenario.model_copy(update={"load_inputs": inputs}), [note]


class CoreScenarioEvaluator:
    """The core evaluator facade behind the server's protocol.

    Args:
        catalog: The catalog.
        prices: The price source.
        library: The benchmark library; a project's own entries are layered over it.
    """

    def __init__(self, catalog: Catalog, prices: PriceSource, library: BenchmarkSource) -> None:
        """Keep the collaborators."""
        self._catalog = catalog
        self._prices = prices
        self._library = library
        self._base = Evaluator(catalog, prices, library)

    @property
    def engine_id(self) -> str:
        """``core/<core version>``."""
        return f"core/{__version__}"

    def can_sweep(self, inputs: EvaluationInputs) -> bool:
        """A sweep needs load definitions."""
        return inputs.definitions_source is not None

    def snapshot_ids(self, providers: Iterable[str]) -> dict[str, str]:
        """Return the snapshot id of each provider from the price source."""
        return {p: self._prices.snapshot_id(p) for p in sorted(set(providers))}

    def evaluate(
        self,
        stack: ParsedStack,
        scenario: ScenarioSpec,
        adjustments: PricingAdjustments,
        inputs: EvaluationInputs,
        *,
        with_sweep: bool,
        progress: ProgressCallback | None = None,
    ) -> EvaluationOutput:
        """Apply the scenario and run the load and estimate engines.

        Raises:
            EvaluationInputError: The scenario does not fit the stack, or the definition set
                does not compile.
        """
        stack = apply_default_regions(stack, inputs.default_regions)
        definitions = (
            compiled_definitions(inputs.definitions_source)
            if inputs.definitions_source is not None
            else None
        )
        scenario, driver_notes = _with_known_drivers(scenario, definitions)
        core, ignored = to_core_scenario(stack, scenario, adjustments)
        if inputs.copy_name:
            if definitions is not None:
                definitions = copy_definitions(stack, inputs.copy_name, definitions)
            stack = copy_stack(stack, inputs.copy_name)
            # What the scenario changes on single resources is about the live system.
            core = Scenario(name=core.name, load_inputs=core.load_inputs, pricing=core.pricing)
            ignored = []
        prices = self._prices
        if inputs.snapshots and isinstance(prices, DatedPrices):
            prices = prices.at(dict(inputs.snapshots))
        evaluator = self._base
        if inputs.benchmarks or prices is not self._prices:
            layered = LayeredBenchmarks(inputs.benchmarks, self._library)
            evaluator = Evaluator(self._catalog, prices, layered)
        sink = progress.partial if isinstance(progress, SweepSink) else None
        try:
            result = evaluator.evaluate(
                stack,
                core,
                definitions,
                with_sweep=with_sweep,
                progress=progress,
                on_partial_sweep=sink,
            )
        except MISFITS as exc:
            raise EvaluationInputError(str(exc)) from exc
        finally:
            if prices is not self._prices and isinstance(prices, DatedPrices):
                prices.close()
        notes = _ignored_note(ignored) + driver_notes
        if definitions is None:
            notes.append(NO_DEFINITIONS)
        return EvaluationOutput(
            estimate=mark_unknown_types(result.estimate, stack, self._catalog),
            load=result.load,
            sweep=result.sweep,
            timeline=result.timeline,
            access=result.access,
            scaling=result.scaling,
            notes=notes,
        )

    def suggest_class(
        self,
        stack: ParsedStack,
        scenario: ScenarioSpec,
        adjustments: PricingAdjustments,
        inputs: EvaluationInputs,
        address: str,
        *,
        dimension: str | None = None,
        target: float = DEFAULT_TARGET,
    ) -> ClassSuggestion:
        """Suggest a bigger class for ``address``; see :mod:`stackweight.load.upsize`.

        Raises:
            EvaluationInputError: The scenario does not fit the stack, ``address`` is not in
                it, or the definition set does not compile.
        """
        if inputs.definitions_source is None:
            return ClassSuggestion(address=address, target=target, reason=NO_LOAD_FOR_CLASSES)
        definitions = compiled_definitions(inputs.definitions_source)
        evaluator = self._base
        if inputs.benchmarks:
            layered = LayeredBenchmarks(inputs.benchmarks, self._library)
            evaluator = Evaluator(self._catalog, self._prices, layered)
        return _suggest(
            evaluator, stack, scenario, adjustments, definitions, address, dimension, target
        )

    def _side(self, version: RecordedVersion) -> tuple[engine.Version, PriceSource, bool]:
        """Return a version for the history engine, the prices it reads and if some are lost."""
        prices = self._prices
        lost = False
        if version.snapshots and isinstance(prices, DatedPrices):
            prices = prices.at(dict(version.snapshots))
            lost = version.engine_id == self.engine_id and any(
                prices.snapshot_id(p) != s for p, s in version.snapshots
            )
        library: BenchmarkSource = self._library
        if version.inputs.benchmarks:
            library = LayeredBenchmarks(version.inputs.benchmarks, library)
        evaluator = self._base
        if prices is not self._prices or library is not self._library:
            evaluator = Evaluator(self._catalog, prices, library)
        stack = apply_default_regions(version.stack, version.inputs.default_regions)
        source, output = version.inputs.definitions_source, version.output
        definitions = compiled_definitions(source) if source is not None else None
        # Scans are compared under the baseline of each, as the command line does it.
        spec, _ = _with_known_drivers(version.scenario, definitions)
        scenario, _ = to_core_scenario(stack, spec, version.adjustments, name="baseline")
        side = engine.Version(
            stack=stack,
            definitions=definitions,
            scenario=scenario,
            evaluator=evaluator,
            evaluation=engine.stored(output.estimate, output.load) if output is not None else None,
        )
        return side, prices, lost

    def explain(
        self,
        before: RecordedVersion,
        after: RecordedVersion,
        *,
        same_inputs: bool,
        progress: Callable[[int, int], None] | None = None,
    ) -> Change:
        """Compare two versions with :func:`stackweight_server.history.engine.explain`.

        Raises:
            EvaluationInputError: A version's scenario or definitions no longer fit.
        """
        old, new = self._side(before), self._side(after)
        first = old[0]
        if dict(before.snapshots) == dict(after.snapshots) and (
            before.inputs.benchmarks == after.inputs.benchmarks
        ):
            # One evaluator for both says that no price differs, and shares what it has read.
            first = replace(first, evaluator=new[0].evaluator)
        try:
            return engine.explain(
                first,
                new[0],
                same_inputs=same_inputs,
                lost_prices=(old[2], new[2]),
                progress=progress,
            )
        except MISFITS as exc:
            raise EvaluationInputError(str(exc)) from exc
        finally:
            for _, prices, _ in (old, new):
                if prices is not self._prices and isinstance(prices, DatedPrices):
                    prices.close()


@runtime_checkable
class DatedPrices(Protocol):
    """A price source that can also read an earlier price list."""

    def at(self, snapshots: Mapping[str, str]) -> PriceSource:
        """Return the prices of these snapshots, while they exist."""
        ...

    def close(self) -> None:
        """Close what the source holds open."""
        ...


def _suggest(
    evaluator: Evaluator,
    stack: ParsedStack,
    scenario: ScenarioSpec,
    adjustments: PricingAdjustments,
    definitions: CompiledDefinitions,
    address: str,
    dimension: str | None,
    target: float,
) -> ClassSuggestion:
    scenario, _ = _with_known_drivers(scenario, definitions)
    core, _ = to_core_scenario(stack, scenario, adjustments)
    try:
        return evaluator.suggest_class(
            stack, core, definitions, address, dimension=dimension, target=target
        )
    except MISFITS as exc:
        raise EvaluationInputError(str(exc)) from exc


class EstimateOnlyEvaluator(CoreScenarioEvaluator):
    """Prices a scenario without load figures, whatever the inputs say.

    Args:
        catalog: The catalog.
        prices: The price source.
    """

    def __init__(self, catalog: Catalog, prices: PriceSource) -> None:
        """Use an empty benchmark library; no load is computed."""
        super().__init__(catalog, prices, LibraryBenchmarks([]))

    @property
    def engine_id(self) -> str:
        """``estimate-only/<core version>``."""
        return f"estimate-only/{__version__}"

    def can_sweep(self, inputs: EvaluationInputs) -> bool:  # noqa: ARG002
        """Never: there is no load."""
        return False

    def evaluate(
        self,
        stack: ParsedStack,
        scenario: ScenarioSpec,
        adjustments: PricingAdjustments,
        inputs: EvaluationInputs,
        *,
        with_sweep: bool,  # noqa: ARG002
        progress: ProgressCallback | None = None,
    ) -> EvaluationOutput:
        """Estimate the scenario's cost with no definitions."""
        only = EvaluationInputs(default_regions=inputs.default_regions)
        return super().evaluate(
            stack, scenario, adjustments, only, with_sweep=False, progress=progress
        )

    def suggest_class(
        self,
        stack: ParsedStack,
        scenario: ScenarioSpec,
        adjustments: PricingAdjustments,
        inputs: EvaluationInputs,  # noqa: ARG002
        address: str,
        *,
        dimension: str | None = None,
        target: float = DEFAULT_TARGET,
    ) -> ClassSuggestion:
        """Never suggests: there is no load."""
        return super().suggest_class(
            stack,
            scenario,
            adjustments,
            EvaluationInputs(),
            address,
            dimension=dimension,
            target=target,
        )


def known_types(catalog: Catalog) -> frozenset[str]:
    """Return every type whose price this server can tell, or knows to be somewhere else.

    A Kubernetes object has no cost model of its own. The engine prices it with the nodes or
    pods of its cluster, so it is no unknown type.
    """
    return catalog.known_types() | OBJECT_TYPES | {CHOICE_TYPE}


def mark_unknown_types(estimate: Estimate, stack: ParsedStack, catalog: Catalog) -> Estimate:
    """Mark resources of types the catalog does not know as unpriced with ``unknown_type``.

    Agent payloads are untrusted, so the server lists each type the catalog does not know
    as an ``unknown_type`` warning when it accepts one. Only stacks carrying such warnings are
    changed here: the type is kept for the diagram but never trusted for pricing.
    """
    if not any(w.code == UNKNOWN_TYPE for w in stack.warnings):
        return estimate
    known = known_types(catalog)
    states = dict(estimate.resource_states)
    reasons = dict(estimate.resource_reasons)
    changed = False
    for resource in stack.resources:
        if resource.type in known or resource.address not in states:
            continue
        if states[resource.address] is ResourceState.EXCLUDED:
            continue
        states[resource.address] = ResourceState.UNPRICED
        reasons[resource.address] = f"{UNKNOWN_TYPE}: {resource.type}"
        changed = True
    if not changed:
        return estimate
    return estimate.model_copy(update={"resource_states": states, "resource_reasons": reasons})


def input_hash(
    *,
    stack_id: uuid.UUID,
    scenario: ScenarioSpec,
    adjustments: PricingAdjustments,
    snapshot_ids: Mapping[str, str],
    engine_id: str,
    inputs: EvaluationInputs | None = None,
) -> str:
    """Return the SHA-256 of the canonical JSON of everything an evaluation depends on.

    The scenario's name and version are not part of it, so two scenarios with the same
    content on the same stack share one stored evaluation. The definition set source, the
    project's benchmark entries and its default regions are, so editing any gives a new
    evaluation. Default regions, own prices and the project's decisions about its deployments
    join the hash only when set, so older hashes stay the same.
    """
    inputs = inputs or EvaluationInputs()
    unset = None if adjustments.own_prices else {"own_prices"}
    payload: dict[str, object] = {
        "engine": engine_id,
        "stack": str(stack_id),
        "scenario": scenario.model_dump(mode="json", exclude={"pricing"}),
        "pricing": adjustments.model_dump(mode="json", exclude=unset),
        "snapshots": dict(sorted(snapshot_ids.items())),
        "definitions": inputs.definitions_source,
        "benchmarks": sorted(
            json.dumps(e.model_dump(mode="json"), sort_keys=True) for e in inputs.benchmarks
        ),
    }
    if inputs.default_regions:
        payload["default_regions"] = [list(pair) for pair in sorted(inputs.default_regions)]
    if inputs.system:
        payload["system"] = inputs.system
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
