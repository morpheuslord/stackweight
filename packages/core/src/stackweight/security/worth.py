"""What stands behind an open door: what it costs, what it carries, and the other way in.

The map says how pressing a problem is from the facts alone. These lines help somebody decide what
to do about it: how much traffic a door has in the estimate, so that closing it is no surprise, and
whether people get in through Twingate, Tailscale or a tunnel already.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Final

from stackweight.access.model import PrivateWay

__all__ = ["Worth", "carried", "other_way"]

_NAMES: Final = {
    "twingate": "Twingate",
    "tailscale": "Tailscale",
    "cloudflare": "a Cloudflare tunnel",
}


@dataclass(frozen=True, slots=True)
class Worth:
    """What the estimate says about one resource.

    Attributes:
        monthly: What it costs in a month, in US dollars.
        requests: The requests a second that it handles, on an average day.
    """

    monthly: Decimal | None = None
    requests: float | None = None


def carried(addresses: Iterable[str], worth: Mapping[str, Worth]) -> str | None:
    """Say what the open resources cost and carry together, as far as the estimate knows."""
    known = [w for a in dict.fromkeys(addresses) if (w := worth.get(a)) is not None]
    monthly = sum((w.monthly for w in known if w.monthly), Decimal(0))
    requests = sum(w.requests for w in known if w.requests)
    parts = []
    if monthly >= Decimal("0.01"):
        parts.append(f"costs ${monthly:,.2f} a month")
    if requests >= 0.01:
        rate = f"{requests:,.0f}" if requests >= 10 else f"{requests:.2g}"
        parts.append(f"carries {rate} requests a second on an average day")
    return f"In the estimate, what is open {' and '.join(parts)}." if parts else None


def other_way(addresses: Iterable[str], ways: Sequence[PrivateWay]) -> str | None:
    """Say which private way leads to what is open, so that the door can be closed."""
    wanted = set(addresses)
    fits = [w for w in ways if wanted & {*w.targets, *w.runs_on}]
    if not fits:
        return None
    first = fits[0]
    who = f" for {', '.join(first.who[:3])}" if first.who else ""
    leads = "leads there" if wanted & set(first.targets) else "runs on it"
    return (
        f"{_NAMES[first.service][:1].upper()}{_NAMES[first.service][1:]} {leads} already{who} "
        f"({first.address}), so the open port may not be needed."
    )
