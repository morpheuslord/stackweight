"""Versions of one service that share its requests.

Cloud Run, Container Apps and a Lambda alias divide requests among revisions of the same service.
The code describes one of them, so they are loaded as one group, and the result says so.
"""

from __future__ import annotations

from collections.abc import Sequence

from stackweight.load.balancers.naming import Names, blocks, first, number

__all__ = ["revisions"]

_BLOCKS = {
    "google_cloud_run_v2_service": ("traffic", "percent"),
    "google_cloud_run_service": ("traffic", "percent"),
    "azurerm_container_app": ("traffic_weight", "percentage"),
}


def revisions(names: Names, addresses: Sequence[str]) -> list[str]:
    """Return a remark for each of ``addresses`` whose requests go to several versions of it."""
    out: list[str] = []
    for address in addresses:
        shares = _shares(names, address)
        if len(shares) > 1:
            said = ", ".join(f"{share:g}%" for share in sorted(shares, reverse=True))
            out.append(
                f"{address} divides its requests among revisions ({said}); the code describes "
                "one of them, so they are loaded as one group"
            )
    return out


def _shares(names: Names, address: str) -> list[float]:
    kind = names.type_of(address)
    if kind == "aws_lambda_function":
        for alias in names.users(address, "aws_lambda_alias"):
            added = first(names.get(alias, "routing_config")).get("additional_version_weights")
            if isinstance(added, dict) and added:
                extra = [100 * number(share, 0.0) for share in added.values()]
                return [100 - sum(extra), *extra]
        return []
    block, key = _BLOCKS.get(kind, ("", ""))
    held = names.get(address, "ingress") if kind == "azurerm_container_app" else None
    found = blocks(held, block) if held is not None else names.blocks(address, block)
    return [share for b in found if (share := number(b.get(key), 0.0)) > 0]
