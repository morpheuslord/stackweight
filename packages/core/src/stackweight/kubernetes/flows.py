"""Charge pods' traffic where it leaves: at the nodes or load balancer it passes through.

Pods, Services and Ingresses are names inside the cluster. On the bill, traffic is between
the machines the pods run on, the load balancers in front of them and the services they call,
so each end of a flow becomes one of those before the transfer rules read it. Traffic between
pods of one pool then stays on the pool, and crosses zones as often as two of its nodes are
in different zones, which is how a Service spreads requests unless it is told otherwise.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence

from stackweight.estimate.model import Flow
from stackweight.models.resource import Resource

__all__ = ["through_nodes"]

_FRONTS = ("load_balancer", "public_ip")


def through_nodes(
    flows: Sequence[Flow], resources: Mapping[str, Resource], hosts: Mapping[str, str]
) -> list[Flow]:
    """Return ``flows`` between nodes, load balancers and what is outside the cluster.

    Args:
        flows: The load engine's flows.
        resources: The graph's resources.
        hosts: Workload to the pool its pods run on.
    """
    if not hosts:
        return list(flows)

    def end(address: str) -> str:
        if address in hosts:
            return hosts[address]
        found = resources.get(address)
        if found is not None and found.provider == "kubernetes":
            for front in _FRONTS:
                if f"{address}#{front}" in resources:
                    return f"{address}#{front}"
        return address

    merged: dict[tuple[str, str, str | None, bool], float] = {}
    for flow in flows:
        key = (end(flow.source), end(flow.target), flow.via, flow.assumed)
        merged[key] = merged.get(key, 0.0) + flow.bytes_per_month
    return [
        Flow(source=s, target=t, via=v, bytes_per_month=moved, assumed=a)
        for (s, t, v, a), moved in merged.items()
    ]
