"""How full what a request uses is, and how much of that one action brings."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence

from stackweight.history.capacity import full_at_peak, label_for
from stackweight.history.flow_walk import ops_by_action
from stackweight.history.model import Limit
from stackweight.load.engine import LoadResult
from stackweight.timeline.steady import LimitUse

__all__ = ["Limits", "stem"]


def stem(address: str) -> str:
    """Return the address without its count or key: the group it is one of."""
    return address.rpartition("[")[0] if address.endswith("]") else address


class Limits:
    """How full what a hop uses is, and how much of that the hop brings."""

    def __init__(self, load: LoadResult, labels: Mapping[str, str]) -> None:
        """Read the limits of a load, and what each action asks of them."""
        self.peak = load.routing.peak_factor
        self.labels = labels
        self.by_address: dict[str, list[LimitUse]] = defaultdict(list)
        for limit in load.limits:
            self.by_address[limit.address].append(limit)
        self.members: dict[str, list[str]] = defaultdict(list)
        self.actions: dict[tuple[str, str], dict[str, float]] = {}
        for (address, dimension), demand in load.routing.demand.items():
            self.actions[address, dimension] = demand.by_action
            self.members[stem(address)].append(address)
        self.ops = ops_by_action(load)

    def of(
        self, addresses: Sequence[str], action: str, part: float, scale: float
    ) -> tuple[Limit, float, float] | None:
        """Return the fullest limit, its use, and the use the hop brings.

        Args:
            addresses: What the hop uses.
            action: The action the hop belongs to.
            part: The part of that action's work that the followed action causes.
            scale: How many times today's rate the followed action has.
        """
        names = {*addresses, *(stem(a) for a in addresses)}
        found: list[tuple[float, float, LimitUse]] = []
        for limit in [u for n in sorted(names) for u in self.by_address.get(n, ())]:
            used = full_at_peak(limit, self.peak)
            own = used * self._share(limit, action) * min(1.0, part)
            found.append((used - own + own * scale, own * scale, limit))
        if not found:
            return None
        used, own, limit = max(found, key=lambda f: (f[0], f[2].limit))
        shown = Limit(
            address=limit.address,
            label=label_for(limit.address, self.labels),
            dimension=limit.limit,
            title=limit.label,
            used=used,
            demand=used * limit.capacity,
            capacity=limit.capacity,
            unit=limit.unit,
        )
        return shown, used, own

    def _share(self, limit: LimitUse, action: str) -> float:
        members = {limit.address, *self.members.get(stem(limit.address), ())}
        mine = every = 0.0
        for address in members:
            by_action = self.actions.get((address, limit.limit), {})
            mine += by_action.get(action, 0.0)
            every += sum(by_action.values())
        if every <= 0:  # a limit that is no demand of its own, such as ports or connections
            for name, ops in self.ops.items():
                used = sum(ops.get(a, 0.0) for a in members)
                every += used
                mine += used if name == action else 0.0
        return mine / every if every > 0 else 0.0
