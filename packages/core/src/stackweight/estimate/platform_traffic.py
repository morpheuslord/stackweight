"""What moves between platforms in a month, and what that costs.

A stack that spans clouds, an edge network and hosted databases pays for the paths between
them, spread over many line items: transfer out of one cloud, the NAT gateway on the way, the
other platform's own transfer price. :func:`platform_traffic` adds them up per direction.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping
from decimal import Decimal

from pydantic import BaseModel, ConfigDict

from stackweight.estimate.model import Flow, LineItem

__all__ = ["PlatformTraffic", "platform_traffic"]


class PlatformTraffic(BaseModel):
    """Data moving from one platform to another in an average month.

    Attributes:
        source: The provider it leaves.
        target: The provider it arrives at.
        bytes_per_month: Bytes sent.
        monthly_usd: What moving them costs, on both sides and through any gateway.
        unpriced: Part of the path has no known price, so the cost leaves it out.
        paths: How many pairs of resources it covers.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)

    source: str
    target: str
    bytes_per_month: float
    monthly_usd: Decimal
    unpriced: bool = False
    paths: int


def platform_traffic(
    flows: Iterable[Flow], items: Iterable[LineItem], providers: Mapping[str, str]
) -> list[PlatformTraffic]:
    """Return the traffic between each pair of platforms, most bytes first.

    Args:
        flows: Every flow of the load, each counted once.
        items: The estimate's line items; those priced from a flow carry it.
        providers: The provider of each address. A flow with an end that has none (the
            internet, clients) is not between two platforms.
    """

    def ends(flow: Flow) -> tuple[str, str] | None:
        source, target = providers.get(flow.source), providers.get(flow.target)
        return (source, target) if source and target and source != target else None

    moved: dict[tuple[str, str], float] = defaultdict(float)
    pairs: dict[tuple[str, str], set[tuple[str, str]]] = defaultdict(set)
    for flow in flows:
        key = ends(flow)
        if key is not None and flow.bytes_per_month > 0:
            moved[key] += flow.bytes_per_month
            pairs[key].add((flow.source, flow.target))
    cost: dict[tuple[str, str], Decimal] = defaultdict(Decimal)
    unpriced: set[tuple[str, str]] = set()
    for item in items:
        key = ends(item.flow) if item.flow is not None else None
        if key is None:
            continue
        if item.monthly_usd is not None:
            cost[key] += item.monthly_usd
        if not item.priced:
            unpriced.add(key)
    return [
        PlatformTraffic(
            source=key[0],
            target=key[1],
            bytes_per_month=total,
            monthly_usd=cost[key],
            unpriced=key in unpriced,
            paths=len(pairs[key]),
        )
        for key, total in sorted(moved.items(), key=lambda kv: (-kv[1], kv[0]))
    ]
