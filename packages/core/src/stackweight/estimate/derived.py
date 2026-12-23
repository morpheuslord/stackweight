"""Usage the estimate engine derives from other figures before pricing.

The load engine and the figures entered by hand give usage per resource. Some charges need a
figure that follows from several of them, or from a setting of the scenario, so the engine
fills it in before pricing (:func:`derive_usage`). A figure already given is never replaced.

- **Viewer geography.** When the definitions or the scenario say where viewers are
  (:attr:`UsageContext.viewers`), each CDN distribution gets ``viewer_share_home`` (the share
  served by the edge geography near its region) and ``viewer_share_<geography>`` for each
  other geography with viewers, so data out, requests and data sent to the origin are priced
  per geography. Without the setting every viewer is near the region.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Final

from stackweight.estimate.inputs import EstimateGraph
from stackweight.estimate.model import UsageMap
from stackweight.pricing.edge import VIEWER_GEOGRAPHIES, edge_geography

__all__ = ["EDGE_TYPES", "HOME_SHARE_KEY", "UsageContext", "derive_usage", "share_key"]

EDGE_TYPES: Final = frozenset({"aws_cloudfront_distribution"})
"""CDN types whose prices depend on where viewers are."""
HOME_SHARE_KEY: Final = "viewer_share_home"


def share_key(geography: str) -> str:
    """Return the usage key holding the viewer share of ``geography``."""
    return f"viewer_share_{geography}"


@dataclass(frozen=True, slots=True)
class UsageContext:
    """Settings that derived usage reads.

    Attributes:
        viewers: Share of viewers per geography (:data:`~stackweight.pricing.edge.
            VIEWER_GEOGRAPHIES`), adding up to 1; ``None`` when they are near each
            distribution's region.
    """

    viewers: Mapping[str, float] | None = None


def derive_usage(graph: EstimateGraph, usage: UsageMap, context: UsageContext) -> UsageMap:
    """Return ``usage`` with the derived figures added (see the module docstring)."""
    out = {address: dict(keys) for address, keys in usage.items()}
    if context.viewers:
        _viewer_shares(graph, out, context.viewers)
    return out


def _viewer_shares(graph: EstimateGraph, usage: UsageMap, viewers: Mapping[str, float]) -> None:
    for address, resource in graph.resources.items():
        if resource.type not in EDGE_TYPES or resource.mode == "data":
            continue
        region = graph.region_of(address)
        if region is None:
            continue
        home = edge_geography(region)
        figures = usage.setdefault(address, {})
        shares: dict[str, float] = {HOME_SHARE_KEY: 0.0}
        for name, share in viewers.items():
            if VIEWER_GEOGRAPHIES.get(name) == home:
                shares[HOME_SHARE_KEY] += share
            elif share > 0:
                shares[share_key(name)] = share
        for key, value in shares.items():
            figures.setdefault(key, value)
