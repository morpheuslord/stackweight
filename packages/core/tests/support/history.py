"""Versions of small stacks to compare, priced with made-up prices or the fixture price list."""

from __future__ import annotations

import functools
import tempfile
from collections.abc import Mapping, Sequence
from decimal import Context, Decimal
from pathlib import Path
from typing import Any

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.catalog import Catalog
from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.history.explain import Version
from stackweight.history.model import Change
from stackweight.load.definitions import CompiledDefinitions, compile_definitions
from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.pricing.snapshot_source import SnapshotPriceSource
from stackweight.scenario.evaluator import Evaluation, Evaluator
from stackweight.scenario.model import Scenario
from support.fixture_snapshot import (
    REALISTIC_ANSIBLE,
    REALISTIC_DEFINITIONS,
    REALISTIC_TERRAFORM,
    realistic_snapshot,
)

BASELINE = Scenario(name="Evening peak", is_baseline=True)
GIVEN_ONLY = Scenario(
    name="Evening peak", is_baseline=True, pricing=PricingAdjustments(worked_out_usage=False)
)
"""Without usage figures worked out from the stack, which share the free allowances."""


@functools.cache
def catalog() -> Catalog:
    return Catalog.load_builtin()


@functools.cache
def benchmarks() -> LibraryBenchmarks:
    return LibraryBenchmarks.load_builtin()


@functools.cache
def shop_evaluator() -> Evaluator:
    """Price the realistic shop in ap-south-1 with the fixture price list."""
    with tempfile.TemporaryDirectory() as directory:
        prices = SnapshotPriceSource.load([realistic_snapshot(Path(directory))])
    return Evaluator(catalog(), prices, benchmarks())


@functools.cache
def shop(tool: str = "terraform") -> ParsedStack:
    root = REALISTIC_TERRAFORM if tool == "terraform" else REALISTIC_ANSIBLE
    return parse_stack(root, ParseOptions())


@functools.cache
def shop_load(**replaced: str) -> CompiledDefinitions:
    text = REALISTIC_DEFINITIONS.read_text(encoding="utf-8")
    for name, value in replaced.items():
        start = text.index(f"  {name}: ")
        end = text.index("\n", start)
        line = text[start:end]
        old = line.partition("value: ")[2].partition(",")[0].partition("}")[0]
        text = text[:start] + line.replace(f"value: {old}", f"value: {value}") + text[end:]
    return compile_definitions(text)


def version(
    stack: ParsedStack,
    definitions: CompiledDefinitions | None = None,
    *,
    evaluator: Evaluator | None = None,
    scenario: Scenario = BASELINE,
    evaluation: Evaluation | None = None,
) -> Version:
    return Version(stack, definitions, scenario, evaluator or shop_evaluator(), evaluation)


def changed(stack: ParsedStack, address: str, **attributes: Any) -> ParsedStack:
    """Return the stack with some settings of one resource replaced."""
    out = []
    for r in stack.resources:
        if r.address != address:
            out.append(r)
            continue
        new = dict(r.attributes)
        for name, value in attributes.items():
            old = new.get(name)
            sample = old if old is not None else next(iter(r.attributes.values()))
            new[name] = sample.model_copy(update={"value": value})
        out.append(r.model_copy(update={"attributes": new}))
    return stack.model_copy(update={"resources": out})


def without(stack: ParsedStack, *addresses: str) -> ParsedStack:
    """Return the stack without some resources, and without the edges to them."""
    gone = set(addresses)
    return stack.model_copy(
        update={
            "resources": [r for r in stack.resources if r.address not in gone],
            "edges": [e for e in stack.edges if not {e.source, e.target} & gone],
        }
    )


def renamed(stack: ParsedStack, names: Mapping[str, str]) -> ParsedStack:
    """Return the stack with other addresses, as a rename in the code gives."""
    from stackweight.history.system import renamed_stack

    return renamed_stack(stack, lambda a: names.get(a, a))


def exact_sum(values: Sequence[Decimal | None]) -> Decimal:
    """Add money without rounding."""
    context = Context(prec=400)
    out = Decimal(0)
    for value in values:
        if value is not None:
            out = context.add(out, value)
    return out


def assert_adds_up(change: Change) -> None:
    """The steps add up to the difference, and so do the two totals, to the last digit."""
    difference = Context(prec=400).subtract(change.after.total_usd, change.before.total_usd)
    assert change.delta_usd == difference
    assert exact_sum([s.usd for s in change.steps]) == difference
