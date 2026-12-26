"""Capacity and utilisation per resource and dimension (design section 10.4).

For every ``(address, dimension)`` with demand, the benchmark source gives a capacity and
utilisation is demand over capacity, at average and at peak load. A pair is
``not_assessable`` when no capacity applies: no benchmark entry matches, a formula entry
lacks an input (an instance size that is not published, an attribute that is not known), the
entry's unit is not the dimension's unit, or the dimension is a custom one. The reason is
kept on the figure; nothing is guessed.

Utilisation too large to hold as a finite number is stored as None with the ``high`` band.

Bands follow the global constraints: under 0.60 is ``low``, 0.60 to 0.90 inclusive is
``mid``, above 0.90 is ``high``.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Final, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict

from stackweight.benchmarks.model import CapacityFigure, FigureSource
from stackweight.benchmarks.source import BenchmarkSource
from stackweight.catalog.activation import plain_attributes
from stackweight.estimate.machine import machine_type_name
from stackweight.load.operations import DIMENSION_UNITS, Dimension
from stackweight.load.routing import DemandFigure, RoutingResult
from stackweight.load.trace import TraceStore
from stackweight.models.resource import Resource
from stackweight.models.values import Unknown
from stackweight.pricing.source import InstanceSpec, PriceSource
from stackweight.timeline.sizes import Sizes

__all__ = [
    "BAND_LOW_BELOW",
    "BAND_MID_UP_TO",
    "Band",
    "CapacityGraph",
    "Utilisation",
    "band_of",
    "capacity_for",
    "instance_spec_of",
    "utilisation",
]

type Band = Literal["low", "mid", "high", "not_assessable"]

BAND_LOW_BELOW: Final = 0.60
"""Utilisation below this is ``low``."""
BAND_MID_UP_TO: Final = 0.90
"""Utilisation up to and including this is ``mid``; above it is ``high``."""


class CapacityGraph(Protocol):
    """What capacity lookups need from a graph. ``StackGraph`` satisfies it."""

    @property
    def resources(self) -> Mapping[str, Resource]:
        """Resources by address."""
        ...

    def region_of(self, address: str) -> str | None:
        """Return the resource's known region, or None."""
        ...


@runtime_checkable
class _Explains(Protocol):
    def lookup(
        self, resource: Resource, dimension: Dimension, spec: InstanceSpec | None
    ) -> CapacityFigure | Unknown: ...


class Utilisation(BaseModel):
    """Demand against capacity for one resource and dimension.

    Attributes:
        address: The resource address.
        dimension: The capacity dimension.
        demand: The demand figure from routing.
        capacity: The capacity found, or None when the pair is not assessable.
        util_avg: Utilisation at average load, with the instances its scaling has then; None when
            not assessable or unbounded.
        util_peak: The same at peak load.
        band: ``low``, ``mid``, ``high`` or ``not_assessable``.
        reason: Why the pair is not assessable, or why utilisation is unbounded.
        trace_id: The trace node of the peak utilisation, when there is a capacity.
        instances: The instances, or the units of a table, that its scaling has at the peak; None
            when these are as many as it starts with.
        util_at_start: Utilisation at peak load if it stayed at the number it starts with.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    address: str
    dimension: str
    demand: DemandFigure
    capacity: CapacityFigure | None
    util_avg: float | None
    util_peak: float | None
    band: Band
    reason: str | None = None
    trace_id: str | None = None
    instances: float | None = None
    util_at_start: float | None = None

    @property
    def assessable(self) -> bool:
        """Whether a capacity applies to this pair."""
        return self.band != "not_assessable"


def band_of(util_peak: float | None, *, assessable: bool = True) -> Band:
    """Return the band for a peak utilisation; None (unbounded) is ``high``."""
    if not assessable:
        return "not_assessable"
    if util_peak is None or util_peak > BAND_MID_UP_TO:
        return "high"
    return "low" if util_peak < BAND_LOW_BELOW else "mid"


def instance_spec_of(
    resource: Resource, region: str | None, prices: PriceSource
) -> InstanceSpec | None:
    """Return the published size of the machine type ``resource`` names, if known."""
    if region is None:
        return None
    name = machine_type_name(resource.provider, plain_attributes(resource.attributes))
    if isinstance(name, str):
        return prices.instance_spec(resource.provider, name, region)
    return None


def _ratio(demand: float, capacity: float) -> float | None:
    value = demand / capacity
    return value if math.isfinite(value) else None


def capacity_for(
    resource: Resource,
    dimension: str,
    spec: InstanceSpec | None,
    benchmarks: BenchmarkSource,
) -> CapacityFigure | str:
    """Return the capacity of ``resource`` on ``dimension``, or the reason there is none.

    Args:
        resource: The resource, as the graph holds it (or a copy with another machine type).
        dimension: The capacity dimension.
        spec: The published size of its machine type (:func:`instance_spec_of`), if known.
        benchmarks: Where capacities come from.
    """
    if dimension not in Dimension.__members__.values():
        return f"no benchmarks for the custom dimension {dimension}"
    dim = Dimension(dimension)
    if dim is Dimension.STORAGE_BYTES:
        return "storage growth per month is not compared with a capacity"
    if isinstance(benchmarks, _Explains):
        found = benchmarks.lookup(resource, dim, spec)
    else:
        found = benchmarks.capacity(resource, dim, spec) or Unknown.of(
            f"no benchmark for {resource.type} on {dim.value}"
        )
    if isinstance(found, Unknown):
        return found.reason_text()
    expected = DIMENSION_UNITS[dim]
    if found.unit != expected:
        return f"benchmark {found.entry_id} is in {found.unit}; demand is in {expected}"
    return found


_SIZED: Final = frozenset(d.value for d in Dimension if d is not Dimension.STORAGE_BYTES)
"""Dimensions whose capacity lookup may read the instance size."""


class _Lookup:
    """Capacity lookups for one graph, caching instance sizes per address."""

    def __init__(
        self,
        graph: CapacityGraph,
        benchmarks: BenchmarkSource,
        prices: PriceSource,
        sizes: Sizes,
    ) -> None:
        self.graph = graph
        self.benchmarks = benchmarks
        self.prices = prices
        self.sizes = sizes
        self.specs: dict[str, InstanceSpec | None] = {}

    def find(self, address: str, dimension: str) -> CapacityFigure | str:
        """Return the capacity, or the reason there is none."""
        found, size = self._look_up(address, dimension), self.sizes.get((address, dimension))
        if size is None or size.value is None or size.value <= 0:
            return found
        if isinstance(found, CapacityFigure) and math.isclose(found.value, size.value):
            return found
        return _figure(size.value, size.source, dimension)

    def _look_up(self, address: str, dimension: str) -> CapacityFigure | str:
        resource = self.graph.resources.get(address)
        if resource is None:
            return f"{address} is not in the graph"
        if dimension not in _SIZED:
            return capacity_for(resource, dimension, None, self.benchmarks)
        if address not in self.specs:
            region = self.graph.region_of(address)
            self.specs[address] = instance_spec_of(resource, region, self.prices)
        return capacity_for(resource, dimension, self.specs[address], self.benchmarks)


def _figure(value: float, source: str, dimension: str) -> CapacityFigure:
    """Return a size of the load model as a capacity figure."""
    return CapacityFigure(
        value=value,
        entry_id=source,
        method="derived",
        source=FigureSource(title=source),
        unit=DIMENSION_UNITS[Dimension(dimension)],
        scope="instance",
    )


def utilisation(
    routing: RoutingResult,
    graph: CapacityGraph,
    benchmarks: BenchmarkSource,
    prices: PriceSource,
    trace: TraceStore,
    sizes: Sizes | None = None,
) -> list[Utilisation]:
    """Compare every demand figure with its capacity.

    Args:
        routing: The routing result.
        graph: The stack graph, for resources and regions.
        benchmarks: Where capacities come from.
        prices: Used only for published instance sizes (``spec`` in formula entries).
        trace: Where capacity and utilisation nodes are added.
        sizes: What the load model knows about machines and groups; it wins over the library.

    Returns:
        One figure per demand pair, sorted by address and dimension.
    """
    lookup = _Lookup(graph, benchmarks, prices, sizes or {})
    out: list[Utilisation] = []
    for (address, dimension), demand in sorted(routing.demand.items()):
        found = lookup.find(address, dimension)
        if isinstance(found, str):
            out.append(
                Utilisation(
                    address=address,
                    dimension=dimension,
                    demand=demand,
                    capacity=None,
                    util_avg=None,
                    util_peak=None,
                    band="not_assessable",
                    reason=f"not assessable: {found}",
                )
            )
            continue
        cap_node = trace.add(
            f"{dimension} capacity of {address}",
            found.value,
            found.unit,
            expression=f"benchmark {found.entry_id} ({found.method}, {found.scope})",
            ref=found.entry_id,
        )
        size, grew = lookup.sizes.get((address, dimension)), {}
        util_avg = _ratio(demand.per_s_avg, found.value * (size.usual if size else 1.0))
        first = _ratio(demand.per_s_peak, found.value)
        if size is not None and size.peak > 1 + 1e-6:
            grew = {"instances": size.count, "util_at_start": first}
            found = found.model_copy(update={"value": found.value * size.peak})
            cap_node = trace.add(
                f"{dimension} capacity of {address} at the peak",
                found.value,
                found.unit,
                expression=f"what {size.start:g} can do, for the {size.count:g} that scaling has",
                children=(cap_node,),
                ref=address,
            )
        util_peak = _ratio(demand.per_s_peak, found.value)
        node = trace.add(
            f"{dimension} utilisation of {address} (peak)",
            util_peak,
            "ratio",
            expression="peak demand / capacity",
            children=(demand.trace_id, cap_node),
            ref=address,
        )
        out.append(
            Utilisation(
                address=address,
                dimension=dimension,
                demand=demand,
                capacity=found,
                util_avg=util_avg,
                util_peak=util_peak,
                band=band_of(util_peak),
                reason=None if util_peak is not None else "utilisation is unbounded",
                trace_id=node,
                **grew,
            )
        )
    return out
