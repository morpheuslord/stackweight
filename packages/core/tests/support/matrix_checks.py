"""What the matrices share: real prices, a time limit, and the textbook to compare with."""

from __future__ import annotations

import json
import math
from collections.abc import Iterable, Mapping
from datetime import UTC, date, datetime
from decimal import Decimal
from functools import cache
from pathlib import Path
from typing import Any, Final

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.catalog import Catalog
from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.load.definitions import CompiledDefinitions, compile_definitions
from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.pricing.fetchers.base import PriceRow
from stackweight.pricing.snapshot_file import SnapshotHeader
from stackweight.pricing.snapshot_source import SnapshotPriceSource
from stackweight.scenario.evaluator import Evaluation, Evaluator
from stackweight.scenario.model import Scenario
from support.realism import HOME_REGION, REALISM, price_rows

__all__ = [
    "BASELINE",
    "check_sane",
    "evaluate",
    "evaluator",
    "holds",
    "in_region",
    "lines_of",
    "official_rows",
    "price_source",
    "read",
    "waits_of_two",
]

BASELINE: Final = Scenario(
    name="baseline", is_baseline=True, pricing=PricingAdjustments(worked_out_usage=False)
)
"""Only what is given is priced: the bills to compare with are written by hand."""
_SNAPSHOTS: Final = Path(__file__).parents[1] / "fixtures" / "pricing" / "snapshots"
_AT: Final = datetime(2026, 12, 25, tzinfo=UTC)


def lines_of(path: Path) -> Iterable[PriceRow]:
    for line in path.read_text(encoding="utf-8").splitlines():
        data = json.loads(line)
        if "sku" in data:
            yield PriceRow.model_validate({"effective_from": date(2026, 12, 25), **data})


@cache
def official_rows() -> tuple[PriceRow, ...]:
    """Every checked-in row of a provider's own price list, each once."""
    found: dict[tuple[object, ...], PriceRow] = {}
    kubernetes = [_SNAPSHOTS / f"{p}_kubernetes.rows.jsonl" for p in HOME_REGION]
    extracts = [row for provider in HOME_REGION for row in price_rows(provider)]
    whole = lines_of(REALISM / "prices" / "whole_systems.jsonl")
    for row in [*whole, *extracts, *(r for path in kubernetes for r in lines_of(path))]:
        key = (row.provider, row.region, row.service, row.sku, row.term, row.tier_start)
        found.setdefault(key, row)
    return tuple(found.values())


def price_source(rows: Iterable[PriceRow] | None = None) -> SnapshotPriceSource:
    """Return a price source over ``rows``, or over every checked-in official row."""
    kept = list(official_rows() if rows is None else rows)
    headers = {
        provider: SnapshotHeader(
            provider=provider,
            source="matrix",
            created_at=_AT,
            row_count=len(kept),
            sha256_of_rows="0" * 64,
        )
        for provider in HOME_REGION
    }
    return SnapshotPriceSource(headers, kept)


@cache
def evaluator() -> Evaluator:
    """Return the evaluator with the official prices, built once."""
    return Evaluator(Catalog.load_builtin(), price_source(), LibraryBenchmarks.load_builtin())


def in_region(region: str = "ap-south-1", **options: Any) -> ParseOptions:
    """Return options that say where a template without a region goes."""
    return ParseOptions(var_overrides={"AWS::Region": region}, **options)


def read(folder: Path, options: ParseOptions | None = None) -> ParsedStack:
    """Parse a folder; templates go to ap-south-1 unless told."""
    return parse_stack(folder, options or in_region())


def evaluate(
    stack: ParsedStack,
    load: str | CompiledDefinitions | None = None,
    scenario: Scenario = BASELINE,
    *,
    engine: Evaluator | None = None,
    with_sweep: bool = False,
) -> Evaluation:
    """Evaluate a stack and check what must hold for every result."""
    definitions = compile_definitions(load) if isinstance(load, str) else load
    found = (engine or evaluator()).evaluate(stack, scenario, definitions, with_sweep=with_sweep)
    check_sane(found)
    return found


def _numbers(value: object, path: str = "") -> Iterable[tuple[str, float]]:
    if isinstance(value, Mapping):
        for key, inner in value.items():
            yield from _numbers(inner, f"{path}.{key}")
    elif isinstance(value, list | tuple):
        for n, inner in enumerate(value):
            yield from _numbers(inner, f"{path}[{n}]")
    elif isinstance(value, float | Decimal):
        yield path, float(value)


def check_sane(found: Evaluation) -> None:
    """No figure is NaN or infinite, nothing but a credit is negative, and lines add up."""
    for path, number in _numbers(found.model_dump()):
        assert math.isfinite(number), path
    estimate = found.estimate
    lines = sum(
        (i.monthly_usd for i in estimate.line_items if i.monthly_usd is not None), Decimal(0)
    )
    assert lines == estimate.totals.total_usd
    assert estimate.totals.total_usd >= 0
    if found.load is None:
        return
    for limit in found.load.limits:
        assert limit.use_average >= 0, limit
        assert limit.use_peak >= 0, limit
        assert limit.capacity >= 0, limit
    for entry in found.load.latency:
        times = [entry.p50_ms, entry.p95_ms, entry.p99_ms]
        if all(t is not None for t in times):
            assert times == sorted(times), entry  # type: ignore[type-var]


def holds(found: Evaluation) -> tuple[str, str, float]:
    """Return the first limit, its kind, and the multiple of the load at which it is full."""
    assert found.load is not None
    top = found.load.limits[0]
    assert top.holds_until is not None
    return top.address.partition("[")[0], top.limit, top.holds_until


def waits_of_two(service_ms: float, use: float) -> float:
    """Return the mean time in a queue with two channels, exponential work and random arrivals.

    Erlang's formula for two channels: ``service / (1 - use squared)``.
    """
    return service_ms / (1 - use * use)
