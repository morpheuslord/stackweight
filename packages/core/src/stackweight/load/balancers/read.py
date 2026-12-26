"""Read every balancer that a stack's code describes."""

from __future__ import annotations

from dataclasses import replace
from typing import Final

from stackweight.load.balancers.aws import load_balancers, registered
from stackweight.load.balancers.aws_edge import accelerators, apis, distributions, records
from stackweight.load.balancers.azure import front_doors, gateways, pools, traffic_managers
from stackweight.load.balancers.google import forwarding_rules, services
from stackweight.load.balancers.kubernetes import cluster_balancers
from stackweight.load.balancers.model import Balancer, Send
from stackweight.load.balancers.naming import Names
from stackweight.timeline.links import LoadGraph

__all__ = ["read_balancers"]


_READERS: Final = (
    *(records, distributions, accelerators, apis),
    *(forwarding_rules, services),
    *(front_doors, traffic_managers, gateways, pools),
    cluster_balancers,
)


def read_balancers(graph: LoadGraph) -> list[Balancer]:
    """Return the balancers of a stack, each with its listeners and rules.

    Args:
        graph: The stack's graph, as :func:`stackweight.graph.build.build_graph` makes it.
    """
    names = Names(graph)
    found = load_balancers(names, registered(names))
    for read in _READERS:
        found += read(names)
    found = [_counted(names, b) for b in found]
    return sorted({b.address: b for b in found}.values(), key=lambda b: b.address)


def _counted(names: Names, balancer: Balancer) -> Balancer:
    """Fill in how many instances the groups start with that share by their number."""
    if not any(s.counted for x in balancer.listeners for r in x.rules for s in r.sends):
        return balancer

    def send(one: Send) -> Send:
        if not one.counted:
            return one
        return replace(one, count=sum(names.count(a) for a in one.to))

    return replace(
        balancer,
        listeners=tuple(
            replace(x, rules=tuple(replace(r, sends=tuple(map(send, r.sends))) for r in x.rules))
            for x in balancer.listeners
        ),
    )
