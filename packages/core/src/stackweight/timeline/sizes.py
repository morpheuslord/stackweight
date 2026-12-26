"""What the load model knows about capacities, for the figures that are given without it.

The benchmark library looks at one resource. The model also looks at what belongs to it: the launch
template of a group, the size set under ``runtime``, the baseline that burst credits fall back to.
Utilisation has to be measured against the same capacity everywhere, so it takes it from here.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from stackweight.timeline.model import LoadModel

__all__ = ["Size", "Sizes", "sizes_of"]

_OF_A_MACHINE: Final = frozenset(
    {"cpu_ms_per_s", "memory_mb", "network_bps", "disk_io_per_s", "disk_bytes_per_s"}
)


@dataclass(frozen=True, slots=True)
class Size:
    """What one resource can do on one dimension.

    Attributes:
        value: What lasts, in the dimension's unit: without credits where there are some.
        source: Where the figure comes from, in words.
        grown: How many times as much there is with every instance scaling may add.
    """

    value: float
    source: str
    grown: float = 1.0


type Sizes = Mapping[tuple[str, str], Size]


def sizes_of(model: LoadModel) -> dict[tuple[str, str], Size]:
    """Return the sizes of the machines and groups of a model, by address and dimension.

    Quotas, services and pods keep the figures they have.
    """
    out: dict[tuple[str, str], Size] = {}
    for station in model.stations:
        pool = model.pools[station.pool]
        if not station.per_instance or station.dimension not in _OF_A_MACHINE:
            continue
        if pool.group.type.startswith("kubernetes_"):  # the cluster's own rows say how many pods
            continue
        lasting, source = station.capacity, station.source
        burst = station.burst
        if burst is not None and station.kind == "queue" and not station.unlimited:
            lasting = min(lasting, burst.baseline)
            if lasting < station.capacity:
                source = f"{source}, without burst credits"
        rule = pool.group.scaling
        grown = 1.0
        if rule is not None and rule.acts:  # bounds alone add no instance
            grown = max(rule.max / max(pool.instances, 1e-9), 1.0)
        for address in pool.members:
            value = lasting * pool.instances / len(pool.members)
            out[address, station.dimension] = Size(value, source, grown)
    return out
