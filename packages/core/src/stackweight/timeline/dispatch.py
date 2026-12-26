"""How requests are handed out to the instances of a group, as data.

A load balancer, a Kubernetes Service, an ingress or a mesh decides which instance gets a
request. What the code does not say keeps the platform's default. The simulation uses it for the
queues in front of the instances and for what happens while instances join, leave or fail.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from stackweight.timeline.scaling import Unread

__all__ = ["Algorithm", "Dispatch", "Health"]

type Algorithm = Literal["random", "round_robin", "least_requests", "two_choices", "hash"]


@dataclass(frozen=True, slots=True)
class Health:
    """How a balancer notices that an instance works again or no longer.

    Attributes:
        every: Seconds between two checks.
        fails_after: Failed checks in a row until an instance gets nothing more.
        joins_after: Good checks in a row until one gets requests.
        timeout: Seconds a check waits for its answer.
    """

    every: float
    fails_after: int
    joins_after: int
    timeout: float = 0.0


@dataclass(frozen=True, slots=True)
class Dispatch:
    """How the requests of a group reach its instances.

    Attributes:
        name: What does it, shown in results.
        algorithm: ``random``: any instance, whatever it does (iptables, an NLB's hash over many
            clients); ``round_robin``: in turn, by each of ``balancers``; ``least_requests``: the
            one with the fewest requests; ``two_choices``: the better of two picked at random;
            ``hash``: by a key, so instances get uneven shares.
        balancers: How many nodes hand out requests, each on its own.
        sticky: Seconds a client stays with its instance; 0 for every request on its own.
        slow_start: Seconds in which a new instance's share grows from nothing to that of others.
        zones: Instances by zone at the start; empty when they are not known.
        cross_zone: Whether every zone's share goes to all instances. When it doesn't, each zone
            gets the same share, whatever its number of instances.
        health: Its checks.
        drain: Seconds a leaving instance keeps the requests it has.
        weights: Relative shares of single instances, where the code sets them, by address.
        facts: Ids of the facts it rests on.
        source: The resource it comes from.
        unread: Parts that could not be used, each with the reason.
    """

    name: str
    algorithm: Algorithm = "random"
    balancers: int = 1
    sticky: float = 0.0
    slow_start: float = 0.0
    zones: tuple[tuple[str, float], ...] = ()
    cross_zone: bool = True
    health: Health | None = None
    drain: float = 0.0
    weights: dict[str, float] = field(default_factory=dict)
    facts: tuple[str, ...] = ()
    source: str | None = None
    unread: tuple[Unread, ...] = ()
