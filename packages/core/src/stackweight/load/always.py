"""Work that is always there: what of the load stays as it is while the rest grows.

Two things are said about an action by the way it is written:

- it does not grow with the users when its rate has no count driver in it: a plain number, or a
  rate driver without ``per``;
- it is no busier at the peak when the load profile gives it a ``steady`` shape of its own, as in
  ``per_action: {containers: {kind: steady}}``.

Containers that run all day are both. What they take is there with ten users and with a thousand.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field

from stackweight.load.definitions import CompiledDefinitions
from stackweight.load.drivers import LoadInputs
from stackweight.load.parts import owner_of

__all__ = ["Staying", "growth", "steady_actions"]


def steady_actions(defs: CompiledDefinitions, inputs: LoadInputs) -> frozenset[str]:
    """Return the actions that are no busier at the peak than on average."""
    profile = inputs.load_profile or defs.doc.load_profile
    if profile is None:
        return frozenset()
    named = {name for name, shape in profile.per_action.items() if shape.kind == "steady"}
    return frozenset(a for a in defs.doc.actions if a in named or owner_of(a) in named)


def growth(now: Mapping[str, float], twice: Mapping[str, float]) -> dict[str, float]:
    """Return how far each action follows the users: 1 when it doubles with them, 0 when it stays.

    Args:
        now: Events per second by action.
        twice: The same with every count driver doubled.
    """
    return {
        name: min(max(twice.get(name, 0.0) / rate - 1, 0.0), 1.0) if rate > 0 else 1.0
        for name, rate in now.items()
    }


@dataclass(frozen=True, slots=True)
class Staying:
    """What of the load stays while the rest grows.

    Attributes:
        peak: Peak load as a multiple of the average.
        steady: Actions that are no busier at the peak.
        follows: How far each action follows the users (see :func:`growth`); 1 when not named.
    """

    peak: float = 1.0
    steady: Collection[str] = frozenset()
    follows: Mapping[str, float] = field(default_factory=dict)

    def at_peak(self, action: str) -> float:
        """Return the load of an action at the peak as a multiple of its average."""
        return 1.0 if action in self.steady else self.peak

    def shares(self, parts: Sequence[tuple[str, float]]) -> tuple[float, float]:
        """Return the parts of a limit's use that stay at the peak and when the users grow.

        Args:
            parts: Each action that uses the limit, with what it takes at average load.

        Returns:
            The share of the average use that is the same at the peak, and the share of the use at
            the peak that is the same with more users.
        """
        average = sum(amount for _, amount in parts)
        if average <= 0:
            return 0.0, 0.0
        calm = sum(amount for name, amount in parts if name in self.steady)
        high = [(name, amount * self.at_peak(name)) for name, amount in parts]
        kept = sum(amount * (1 - self.follows.get(name, 1.0)) for name, amount in high)
        return calm / average, kept / sum(amount for _, amount in high)
