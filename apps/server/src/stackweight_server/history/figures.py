"""What the history keeps of an evaluation, and what moved between two of them."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Final

from stackweight.estimate.model import Estimate
from stackweight_server.db.models import EvaluationRecord, Scan
from stackweight_server.evaluation.evaluator import (
    EvaluationInputError,
    EvaluationOutput,
    compiled_definitions,
)
from stackweight_server.evaluation.scenario import ScenarioSpec
from stackweight_server.history import engine

PROVIDER_NAMES: Final[Mapping[str, str]] = {"aws": "AWS", "azure": "Azure", "gcp": "Google Cloud"}
NO_PRICES = "none"
"""Snapshot id of a provider without a price list."""


@dataclass(frozen=True, slots=True)
class Figures:
    """The figures a list shows for a scan.

    Attributes:
        total_usd: The monthly total; ``None`` when nothing in it has a price, which is not
            the same as costing nothing.
        holds_users: Users it can hold.
        needs_users: Users its load definition asks for.
    """

    total_usd: Decimal | None
    holds_users: float | None
    needs_users: float | None


def total_of(estimate: Estimate) -> Decimal | None:
    """Return the monthly total, or ``None`` when no part of a stack with parts has a price."""
    priced = any(i.priced for i in estimate.line_items)
    if not priced and any(not i.priced for i in estimate.line_items):
        return None
    return estimate.totals.total_usd


def figures_of(
    output: EvaluationOutput, spec: ScenarioSpec, definitions_source: str | None
) -> Figures:
    """Return the figures of an evaluation of ``spec`` with a load definition."""
    holds: float | None = None
    needs: float | None = None
    if definitions_source is not None and output.load is not None:
        try:
            compiled = compiled_definitions(definitions_source)
        except EvaluationInputError:
            compiled = None
        holds, needs = engine.users_held(output.estimate, output.load, compiled, spec.load_inputs)
    return Figures(total_of(output.estimate), holds, needs)


def record_on(scan: Scan, record: EvaluationRecord, figures: Figures) -> None:
    """Make an evaluation the one the history shows for a scan."""
    scan.recorded_evaluation_id = record.id
    scan.total_usd = figures.total_usd
    scan.holds_users = figures.holds_users
    scan.needs_users = figures.needs_users


def difference(after: Decimal | None, before: Decimal | None) -> Decimal | None:
    """Return what one total is more than another, or ``None`` when one is not known."""
    return after - before if after is not None and before is not None else None


def by_address(estimate: Estimate) -> dict[str, Decimal]:
    """Return the monthly cost per address."""
    out: dict[str, Decimal] = {}
    for item in estimate.line_items:
        if item.monthly_usd is not None:
            out[item.address] = out.get(item.address, Decimal(0)) + item.monthly_usd
    return out


def largest_moves(
    before: Estimate, after: Estimate, labels: Mapping[str, str], most: int = 3
) -> str:
    """Return what moved the most between two estimates of one stack, in one line."""
    a, b = by_address(before), by_address(after)
    moves = {k: b.get(k, Decimal(0)) - a.get(k, Decimal(0)) for k in a.keys() | b.keys()}
    ranked = sorted((-abs(v), k) for k, v in moves.items() if v)
    return ", ".join(
        f"{_called(k, labels)} {engine.money(moves[k], signed=True)}" for _, k in ranked[:most]
    )


def _called(address: str, labels: Mapping[str, str]) -> str:
    """Return a short name for what a line of an estimate is about.

    A part the engine adds is named after its resource, and what belongs to a whole account,
    such as a discount, after its provider.
    """
    if address in labels:
        return labels[address]
    kind, _, provider = address.partition(".")
    if kind == "adjustment":
        return f"{PROVIDER_NAMES.get(provider, provider)} discounts and credits"
    return labels.get(address.partition("#")[0], address)
