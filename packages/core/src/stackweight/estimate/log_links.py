"""Follows logs from what writes them to where they are kept, for figures that are worked out.

What a function or a flow log writes goes to one log group, which keeps it for its retention.
Once every writer of a group has a figure, given or worked out, the group's own follow from it,
as :func:`~stackweight.estimate.derived.derive_usage` does for figures that are given.
"""

from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Final

from stackweight.estimate.derived import (
    DAYS_PER_MONTH,
    LOG_COMPRESSION_RATIO,
    LOG_INGESTED_KEY,
    LOG_STORED_KEY,
    UsageTargets,
    as_number,
    attribute,
    months_kept,
)
from stackweight.estimate.model import UsageMap
from stackweight.estimate.worked_out import Finding

__all__ = ["LogLinks"]

_LOGS_PAGE: Final = "https://aws.amazon.com/cloudwatch/pricing/"


class LogLinks:
    """Links from what writes logs to its log group.

    Args:
        targets: The log groups of the stack and what writes to each.
        month: The month of the stack's life that is priced.
    """

    def __init__(self, targets: UsageTargets, month: int) -> None:
        """Keep the links."""
        self._targets = targets
        self._month = month

    def __call__(self, at: Mapping[str, UsageMap], found: set[tuple[str, str]]) -> list[Finding]:
        """Return the figures of log groups, and of what writes to a group that has one."""
        out: list[Finding] = []
        for address, resource in self._targets.logs:
            writers = self._targets.log_writers.get(address, [])
            taken = _figure(at, [address], LOG_INGESTED_KEY)
            sent = _figure(at, writers, LOG_INGESTED_KEY) if writers else None
            worked = (address, LOG_INGESTED_KEY) in found
            if taken is not None and worked:
                out += [
                    _nothing(w, "What it writes is counted at its log group")
                    for w in writers
                    if _figure(at, [w], LOG_INGESTED_KEY) is None
                ]
            elif taken is None and sent is not None:
                out.append(_nothing(address, "What it takes in is counted where it is written"))
                worked = True
            kept = sent if sent is not None and sent["mid"] > 0 else taken
            days = as_number(attribute(resource, "retention_in_days"))
            if kept is None or days is None or not worked:
                continue
            months = months_kept(self._month, days / DAYS_PER_MONTH if days > 0 else math.inf)
            held = {end: value * months * LOG_COMPRESSION_RATIO for end, value in kept.items()}
            time = f"for {days:g} days" if days > 0 else "for ever, as no retention is set"
            out.append(
                Finding(
                    address=address,
                    key=LOG_STORED_KEY,
                    mid=held["mid"],
                    low=held.get("low", held["mid"]),
                    high=held.get("high", held["mid"]),
                    reason=f"What it takes in is kept {time}, compressed to 15% of its size",
                    reference=_LOGS_PAGE,
                )
            )
        return out


def _figure(at: Mapping[str, UsageMap], addresses: list[str], key: str) -> dict[str, float] | None:
    """Return the sum of a figure over resources at each end, or ``None`` when one is missing."""
    out: dict[str, float] = {}
    for end, usage in at.items():
        values = [as_number(usage.get(address, {}).get(key)) for address in addresses]
        known = [value for value in values if value is not None]
        if len(known) < len(values):
            return None
        out[end] = math.fsum(known)
    return out


def _nothing(address: str, reason: str) -> Finding:
    return Finding(address, LOG_INGESTED_KEY, 0.0, 0.0, 0.0, reason, _LOGS_PAGE)
