"""Services that are bought in units: their number, how it changes, and what one can do.

A node of Spanner, a throughput unit of Event Hubs or an instance of Application Gateway is to the
load model what a machine is to a group: each brings its share of the capacity, and more of them
serve more. A platform's reader says how many there are at first and how their number changes.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field

from stackweight.timeline.links import Links
from stackweight.timeline.scaling import Scaling

__all__ = ["Reader", "Serverless", "Units"]


@dataclass(frozen=True, slots=True)
class Units:
    """The units of one resource.

    Attributes:
        count: How many there are at first.
        scaling: How their number changes, or None when it stays.
        ready_after: Seconds until a new one serves.
        each: What the provider says that one does, by dimension, with the fact it rests on.
        machine: Whether a unit is a machine with a known CPU, which requests can work on.
        vcpus: The CPUs of one, for a machine.
        memory: Bytes of memory of one, for a machine.
        facts: Ids of the facts used.
    """

    count: float
    scaling: Scaling | None = None
    ready_after: float = 0.0
    each: Mapping[str, tuple[float, str]] = field(default_factory=dict)
    machine: bool = False
    vcpus: float | None = None
    memory: float | None = None
    facts: tuple[str, ...] = ()


type Reader = Callable[[str, Links], Units | None]
"""Reads the units of the resource at an address, or None when it has none."""


@dataclass(frozen=True, slots=True)
class Serverless:
    """How a platform runs as many instances as the requests need.

    Attributes:
        low: Fewest instances.
        high: Most instances.
        concurrency: Requests one instance takes at once.
        share: The share of these it aims to use; 0 when they don't count.
        cpu_share: The share of the CPU it aims to use; 0 when it doesn't count.
        grow: Most instances added a second, or None.
        vcpus: CPUs of an instance.
        memory: Bytes of memory of an instance.
        spare: Instances kept ready beside those in use while there is load, which are paid for.
        keeps: Seconds an instance that nothing needs stays, or None for the platform's usual.
        payer: The plan whose price follows the instances.
        facts: Ids of the facts used.
    """

    low: float
    high: float
    concurrency: float
    share: float = 1.0
    cpu_share: float | None = None
    grow: float | None = None
    vcpus: float | None = None
    memory: float | None = None
    spare: float = 0.0
    keeps: float | None = None
    payer: str | None = None
    facts: tuple[str, ...] = ()
