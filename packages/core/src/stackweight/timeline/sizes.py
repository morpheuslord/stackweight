"""What the load model knows about capacities, for the figures that are given without it.

The benchmark library looks at one resource. The model also looks at what belongs to it: the launch
template of a group, the size set under ``runtime``, the baseline that burst credits fall back to,
and the instances that its scaling adds. Utilisation has to be measured against the same capacity
everywhere, so it takes it from here.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Final

from stackweight.timeline.model import LoadModel, Pool, Station
from stackweight.timeline.steady import Settled, most_instances

__all__ = ["Size", "Sizes", "at_start", "sizes_of"]

_OF_A_MACHINE: Final = frozenset(
    {"cpu_ms_per_s", "memory_mb", "network_bps", "disk_io_per_s", "disk_bytes_per_s"}
)
_QUERIES: Final = ("db_read_per_s", "db_write_per_s", "cache_read_per_s", "cache_write_per_s")
_SMALL: Final = 1e-6


@dataclass(frozen=True, slots=True)
class Size:
    """What one resource can do on one dimension.

    Attributes:
        value: What lasts, in the dimension's unit, with the instances it starts with: without
            credits where there are some. None where the benchmark library has the figure.
        source: Where the figure comes from, in words.
        usual: How many times as much there is with the instances it has at the average load.
        peak: The same at the peak.
        most: The same with every instance scaling may add.
        aim: The use that its scaling keeps: under it, no instance is added.
        start: The instances it starts with, or its units.
        whole: Whether these come in whole numbers.
    """

    value: float | None
    source: str
    usual: float = 1.0
    peak: float = 1.0
    most: float = 1.0
    aim: float = 1.0
    start: float = 1.0
    whole: bool = True

    @property
    def count(self) -> float:
        """The instances at the peak."""
        return self.start * self.peak

    def grown(self, use: float) -> float:
        """Return how many times its instances there are where the first ones would be so busy."""
        wanted = self.start * use / self.aim
        wanted = math.ceil(wanted - _SMALL * max(wanted, 1.0)) if self.whole else wanted
        return min(max(wanted / self.start, 1.0), self.most)


type Sizes = Mapping[tuple[str, str], Size]


def at_start(sizes: Sizes) -> dict[tuple[str, str], Size]:
    """Return the sizes with the instances the groups start with."""
    return {k: replace(s, usual=1.0, peak=1.0) for k, s in sizes.items()}


def _events(model: LoadModel, station: Station) -> float:
    """Return the events that go into one unit of a limit, as the demand on it is counted."""
    rates = [a.rate for a in model.actions]
    units = math.fsum(rates[a] * n for a, n in station.work.items())
    return math.fsum(rates[a] * n for a, n in station.visits.items()) / units if units > 0 else 0.0


def _machine(model: LoadModel, pool: Pool, station: Station) -> tuple[float | None, str]:
    """Return what one member of a group can do for as long as it takes."""
    # A cluster's own rows say how many pods; quotas and databases keep the figures they have.
    if pool.group.type.startswith("kubernetes_") or station.dimension == "queries":
        return None, ""
    if not station.per_instance:
        return station.capacity * _events(model, station), "provisioned capacity"
    if station.dimension not in _OF_A_MACHINE:
        if pool.group.units is None:
            return None, ""
        value = station.capacity * pool.instances * _events(model, station)
        return value / len(pool.members), station.source
    lasting, source, burst = station.capacity, station.source, station.burst
    if burst is not None and station.kind == "queue" and not station.unlimited:
        lasting = min(lasting, burst.baseline)
        if lasting < station.capacity:
            source = f"{source}, without burst credits"
    return lasting * pool.instances / len(pool.members), source


def _aim(pool: Pool, station: Station, use: float, peak: float, most: float) -> float:
    """Return the use that scaling keeps, from what it did at the peak or else from its target."""
    if 1 < peak < most and use > 0:
        return use
    rule, elastic = station.autoscale or pool.group.scaling, pool.group.elastic
    if elastic is not None:
        return elastic.share if 0 < elastic.share <= 1 else 1.0
    follows = station.autoscale is not None or station.dimension == "cpu_ms_per_s"
    if rule is not None and rule.target and follows and rule.metric == "cpu":
        return min(rule.target / 100, 1.0)
    return 1.0


def sizes_of(
    model: LoadModel, average: Settled | None = None, peak: Settled | None = None
) -> dict[tuple[str, str], Size]:
    """Return the sizes of the machines and groups of a model, by address and dimension.

    Args:
        model: The model.
        average: Its steady state at average load, with the instances its scaling has then.
        peak: The same at peak load.
    """
    out: dict[tuple[str, str], Size] = {}
    limits = most_instances(model)
    for s, station in enumerate(model.stations):
        p = station.pool
        pool, start = model.pools[p], model.pools[p].instances
        if not station.per_instance and station.autoscale is None:
            continue
        value, source = _machine(model, pool, station)
        usual = high = most = 1.0
        if station.autoscale is not None:
            start = station.capacity
            usual, high = (f.system.capacity[s] / start if f else 1.0 for f in (average, peak))
            most = max(station.autoscale.max / start, 1.0)
        elif not pool.group.type.startswith("kubernetes_"):
            start = max(start, 1e-9)
            usual, high = (f.system.ready[p] / start if f else 1.0 for f in (average, peak))
            most = max(limits[p] / start, 1.0)
        if value is None and most <= 1:
            continue
        use = peak.system.use[s] if peak is not None else 0.0
        aim = _aim(pool, station, use, high, most)
        if (
            value and station.dimension in _OF_A_MACHINE
        ):  # against what lasts, and not what credits allow for a while
            aim *= station.capacity * pool.instances / len(pool.members) / value
        elastic = pool.group.elastic
        whole = station.autoscale is None and (elastic is None or elastic.kind != "acu")
        size = Size(value, source, usual, high, most, aim, start, whole)
        names = _QUERIES if station.dimension == "queries" else (station.dimension,)
        for address in pool.members:
            for name in names:
                out[address, name] = size
    return out
