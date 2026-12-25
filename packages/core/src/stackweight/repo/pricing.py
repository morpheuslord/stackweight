"""What a system costs and holds, worked out here from price files or by the server."""

from __future__ import annotations

import functools
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Protocol

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.catalog.loader import Catalog
from stackweight.errors import StackweightError
from stackweight.history.explain import explain
from stackweight.history.figures import Figures, figures
from stackweight.history.measure import total
from stackweight.history.model import Change
from stackweight.history.version import Version
from stackweight.load.definitions import CompiledDefinitions, compile_definitions
from stackweight.load.schema import DefinitionError
from stackweight.models.parsed_stack import ParsedStack
from stackweight.pricing.snapshot_source import SnapshotPriceSource
from stackweight.repo.errors import BadProject, RepoError
from stackweight.scenario.evaluator import Evaluation, Evaluator
from stackweight.scenario.model import Scenario

__all__ = ["LocalPricer", "Pricer", "Side", "catalog", "compiled", "evaluator_for"]

BASELINE = Scenario(name="baseline", is_baseline=True)


@dataclass(frozen=True, slots=True)
class Side:
    """One version to look at: its system and its load definition as text."""

    stack: ParsedStack
    load_yaml: str | None


class Pricer(Protocol):
    """Works out what a system costs and holds."""

    def figures(self, side: Side) -> Figures:
        """Return the figures of one version."""
        ...

    def change(self, before: Side, after: Side) -> Change:
        """Return what differs between two versions and why."""
        ...


def compiled(text: str | None, where: str = "the load definition") -> CompiledDefinitions | None:
    """Compile a load definition.

    Raises:
        BadProject: It has errors; the message names each one.
    """
    if text is None:
        return None
    try:
        return compile_definitions(text)
    except DefinitionError as exc:
        wrong = [f"{d.path}: {d.message}" if d.path else d.message for d in exc.diagnostics[:5]]
        msg = f"{where} has errors: {'; '.join(wrong)}"
        raise BadProject(msg, hint="Fix it with stackweight define --edit.") from None


@functools.cache
def _library() -> tuple[Catalog, LibraryBenchmarks]:
    return Catalog.load_builtin(), LibraryBenchmarks.load_builtin()


def catalog() -> Catalog:
    """Return the shipped catalog, loaded once."""
    return _library()[0]


def evaluator_for(snapshots: Sequence[Path]) -> tuple[Evaluator, tuple[str, ...]]:
    """Return an evaluator on price files, and the clouds they have prices for.

    Raises:
        RepoError: A price file cannot be used.
    """
    known, benchmarks = _library()
    try:
        prices = SnapshotPriceSource.load(snapshots)
    except (StackweightError, OSError) as exc:
        raise RepoError(str(exc)) from None
    return Evaluator(known, prices, benchmarks), prices.providers


class LocalPricer:
    """Prices on this machine, from snapshot files.

    Without any file it still tells what the system holds and what differs, with no money in it.
    """

    def __init__(self, snapshots: Sequence[Path]) -> None:
        """Load the price files."""
        self.evaluator, self.providers = evaluator_for(snapshots)

    def figures(self, side: Side) -> Figures:
        """Return the figures of one version."""
        definitions = compiled(side.load_yaml)
        try:
            found = self.evaluator.measure(side.stack, BASELINE, definitions)
        except StackweightError as exc:
            raise RepoError(str(exc)) from None
        evaluation = Evaluation(
            estimate=found.estimate, load=found.load, sweep=None, input_hash="", duration_ms=0
        )
        return figures(evaluation, side.stack, definitions, BASELINE, price_lists=self.providers)

    def change(self, before: Side, after: Side) -> Change:
        """Return what differs between two versions and why."""
        try:
            return explain(self._version(before), self._version(after))
        except StackweightError as exc:
            raise RepoError(str(exc)) from None

    def cost(self, side: Side, address: str) -> Decimal | None:
        """Return what one resource and its parts cost a month; ``None`` without a price."""
        found = self.evaluator.measure(side.stack, BASELINE, compiled(side.load_yaml)).estimate
        own = [
            i.monthly_usd
            for i in found.line_items
            if i.address.partition("#")[0] == address and i.monthly_usd is not None
        ]
        return total(own) if own else None

    def _version(self, side: Side) -> Version:
        return Version(side.stack, compiled(side.load_yaml), BASELINE, self.evaluator)
