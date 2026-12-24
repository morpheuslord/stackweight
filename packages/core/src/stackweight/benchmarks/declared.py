"""Capacity limits written in the load definitions, ahead of the benchmark library.

A plan's limits (60 connections, 100 requests a second) are exact and belong to the account,
so they win over any benchmark for the same resource and dimension.
"""

from __future__ import annotations

from typing import Final

from stackweight.benchmarks.model import BenchmarkEntry, CapacityFigure, FigureSource
from stackweight.benchmarks.source import BenchmarkSource
from stackweight.load.operations import DIMENSION_UNITS, Dimension
from stackweight.models.resource import Resource
from stackweight.models.values import Unknown
from stackweight.pricing.source import InstanceSpec

__all__ = ["DECLARED_ENTRY", "DeclaredLimits"]

DECLARED_ENTRY: Final = "definitions.limit"
"""The entry id shown for a limit that comes from the definitions."""
_LIMITS: Final = "declared_limits"


class DeclaredLimits:
    """A benchmark source that answers with a resource's own declared limit first."""

    def __init__(self, benchmarks: BenchmarkSource) -> None:
        """Wrap ``benchmarks``."""
        self._benchmarks = benchmarks

    @property
    def entries(self) -> list[BenchmarkEntry]:
        """The wrapped source's entries, which class suggestions choose from."""
        found: list[BenchmarkEntry] = getattr(self._benchmarks, "entries", [])
        return found

    def lookup(
        self, resource: Resource, dimension: Dimension, spec: InstanceSpec | None
    ) -> CapacityFigure | Unknown:
        """Return the declared limit, else the wrapped source's figure or its reason."""
        limits = resource.attributes.get(_LIMITS)
        if limits is not None and isinstance(limits.value, dict):
            value = limits.value.get(dimension.value)
            if isinstance(value, int | float):
                return CapacityFigure(
                    value=float(value),
                    entry_id=DECLARED_ENTRY,
                    method="user_measured",
                    source=FigureSource(title="Limit in the load definitions"),
                    unit=DIMENSION_UNITS[dimension],
                    scope="instance",
                )
        lookup = getattr(self._benchmarks, "lookup", None)
        if lookup is not None:
            found: CapacityFigure | Unknown = lookup(resource, dimension, spec)
            return found
        figure = self._benchmarks.capacity(resource, dimension, spec)
        if figure is not None:
            return figure
        return Unknown.of(f"no benchmark for {resource.type} on {dimension.value}")

    def capacity(
        self, resource: Resource, dimension: Dimension, spec: InstanceSpec | None
    ) -> CapacityFigure | None:
        """Return the declared limit, else the wrapped source's figure, or None."""
        found = self.lookup(resource, dimension, spec)
        return found if isinstance(found, CapacityFigure) else None
