"""Address ranges, and how many of them are the internet."""

from __future__ import annotations

import ipaddress
from collections.abc import Mapping
from typing import Final, Literal

__all__ = ["HALF", "Family", "network"]

type Family = Literal["v4", "v6"]

HALF: Final[Mapping[Family, int]] = {"v4": 2**31, "v6": 2**124}
"""From this many addresses on, a rule or a route is about the internet: half of all that are in
use. One for each half is the whole internet, written differently."""


def network(source: str) -> ipaddress.IPv4Network | ipaddress.IPv6Network | None:
    """Return the range that a rule or a route names, or ``None`` for anything else."""
    word = "0.0.0.0/0" if source.lower() in ("*", "internet", "any") else source
    try:
        return ipaddress.ip_network(word, strict=False)
    except ValueError:
        return None
