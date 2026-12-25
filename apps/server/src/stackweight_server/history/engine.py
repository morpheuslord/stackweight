"""The one place where the server calls the core's history engine.

Everything the server knows about deployments, comparisons and merges comes through here, as
plain functions that hold no state, so they can run in a worker thread or another process.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from datetime import datetime
from decimal import Decimal
from typing import Final

from stackweight.estimate.model import Estimate
from stackweight.history.capacity import capacity_of, holds_users, users_of
from stackweight.history.explain import explain as core_explain
from stackweight.history.flow import Flow
from stackweight.history.flow import flow as core_flow
from stackweight.history.ids import content_id
from stackweight.history.measure import State, state_of
from stackweight.history.merge import MergeResult, MergeSide, Side, merge_systems
from stackweight.history.model import Capacity, Change, Step
from stackweight.history.system import SystemSettings, copies, copy_stack, live_stack
from stackweight.history.system import arrange as core_arrange
from stackweight.history.version import Version
from stackweight.history.words import labels_of, money, price_title
from stackweight.load.definitions import CompiledDefinitions
from stackweight.load.drivers import LoadInputs, resolve_peak_factor
from stackweight.load.engine import LoadResult
from stackweight.models.parsed_stack import Deployment, ParsedStack
from stackweight.models.resource import Resource
from stackweight.scenario.evaluator import Evaluation
from stackweight_server.history.views import SystemSettingsBody

__all__ = [
    "Version",
    "arrange",
    "capacity",
    "content_id",
    "copies",
    "copy_stack",
    "deployments",
    "explain",
    "flow",
    "labels_of",
    "live_stack",
    "merge",
    "money",
    "stored",
    "users_held",
]

_LOST_PRICES: Final = (
    "The price list it was worked out with is no longer kept, so this is the difference to the "
    "list used here"
)


def arrange(stack: ParsedStack, settings: SystemSettingsBody) -> ParsedStack:
    """Return a system with the project's decisions about its deployments applied."""
    if not stack.deployments:
        stack = stack.model_copy(update={"deployments": deployments(stack)})
    return core_arrange(stack, SystemSettings.model_validate(settings.model_dump()))


def deployments(stack: ParsedStack) -> list[Deployment]:
    """Return a stack's deployments. One read before they had names has one per framework."""
    if stack.deployments:
        return stack.deployments
    frameworks = stack.frameworks or (
        ["terraform", "ansible"] if stack.stack_kind == "mixed" else [stack.stack_kind]
    )
    return [
        Deployment(name="base" if i == 0 else f, root=".", framework=f)
        for i, f in enumerate(frameworks)
    ]


def stored(estimate: Estimate, load: LoadResult | None) -> Evaluation:
    """Return a stored result as the core's evaluation, for reading its figures."""
    return Evaluation(estimate=estimate, load=load, sweep=None, input_hash="", duration_ms=0)


def _state(
    estimate: Estimate,
    load: LoadResult,
    definitions: CompiledDefinitions,
    inputs: LoadInputs,
    resources: Mapping[str, Resource],
) -> State:
    peak = resolve_peak_factor(definitions, inputs)
    return state_of(stored(estimate, load), peak, resources)


def users_held(
    estimate: Estimate,
    load: LoadResult | None,
    definitions: CompiledDefinitions | None,
    inputs: LoadInputs,
) -> tuple[float | None, float | None]:
    """Return the users a system holds and the users its load definition asks for."""
    asked = users_of(definitions, inputs)
    if load is None or definitions is None:
        return None, asked
    return holds_users(_state(estimate, load, definitions, inputs, {}), asked), asked


def capacity(
    estimate: Estimate,
    load: LoadResult | None,
    definitions: CompiledDefinitions | None,
    inputs: LoadInputs,
    resources: Iterable[Resource],
) -> Capacity | None:
    """Return what a system holds under its load; ``None`` without a load definition."""
    if load is None or definitions is None:
        return None
    by_address = {r.address: r for r in resources}
    profile = inputs.time_profile or definitions.doc.time_profile
    return capacity_of(
        _state(estimate, load, definitions, inputs, by_address),
        users_of(definitions, inputs),
        list(profile) if profile is not None else None,
        labels_of(by_address.values()),
    )


def explain(
    before: Version,
    after: Version,
    *,
    same_inputs: bool = False,
    lost_prices: tuple[bool, bool] = (False, False),
    progress: Callable[[int, int], None] | None = None,
) -> Change:
    """Return everything that differs between two versions, and why the total moved.

    Args:
        before: The version compared from.
        after: The version compared to.
        same_inputs: Price both with the later one's prices and load.
        lost_prices: Whether the price list each version was worked out with has been deleted.
            What such a version cost can then only be measured against another list, and that
            difference is a price change, not something priced for the first time.
        progress: Called with the systems priced so far and in all.
    """
    change = core_explain(before, after, same_inputs=same_inputs, progress=progress)
    if same_inputs or not any(lost_prices):
        return change
    steps = change.steps
    first = next((i for i, s in enumerate(steps) if s.kind != "priced"), len(steps))
    last = next((i for i in range(len(steps), first, -1) if steps[i - 1].kind != "priced"), first)
    told = [
        _as_price(s)
        if s.kind == "priced" and ((i < first and lost_prices[0]) or (i >= last and lost_prices[1]))
        else s
        for i, s in enumerate(steps)
    ]
    return change.model_copy(update={"steps": told})


def _as_price(step: Step) -> Step:
    title = price_title(step.label, step.usd or Decimal(0))
    return step.model_copy(update={"kind": "price", "title": title, "why": _LOST_PRICES})


def flow(
    estimate: Estimate,
    load: LoadResult | None,
    action: str | None,
    scale: float,
    stack: ParsedStack,
    definitions: CompiledDefinitions,
    inputs: LoadInputs,
) -> Flow:
    """Follow one action through everything it sets off.

    Raises:
        ValueError: There is no load, or no such action.
    """
    return core_flow(
        stored(estimate, load),
        action,
        scale,
        stack=stack,
        definitions=definitions,
        inputs=inputs,
    )


def merge(
    base: tuple[ParsedStack, str | None] | None,
    ours: tuple[ParsedStack, str | None],
    theirs: tuple[ParsedStack, str | None],
    choices: Mapping[str, Side],
    settings: SystemSettingsBody | None,
    at: datetime,
) -> MergeResult:
    """Join two versions, each a system and its load definition as text."""
    start, one, two = (
        MergeSide(side[0].model_copy(update={"deployments": deployments(side[0])}), side[1])
        if side is not None
        else None
        for side in (base, ours, theirs)
    )
    if one is None or two is None:  # pragma: no cover - neither may be left out
        raise ValueError("a merge needs two sides")
    decided = SystemSettings.model_validate(settings.model_dump()) if settings else None
    return merge_systems(start, one, two, choices, settings=decided, at=at)
