"""How long the steps are that a simulation takes, for a part of a stack that is played by itself.

A long step is played in short parts while the count of any group moves, and a few are played as
one while nothing is near a limit (:mod:`stackweight.timeline.finer`). How finely a part of a stack
is played so depends on the rest of it too. When only that part is played again, the rest has its
say through what was noted of the whole.
"""

from __future__ import annotations

from bisect import bisect_right
from collections.abc import Collection
from dataclasses import dataclass, field
from itertools import accumulate
from typing import Final

__all__ = ["Others", "Pace"]

_SMALL: Final = 1e-6

type Mover = tuple[str, int]
"""What changes its size: ``pool``, ``kept`` or ``table``, and its position."""


@dataclass(slots=True)
class Pace:
    """What was noted of the steps of a whole stack.

    Attributes:
        rounds: Times its profile was played before the one that counts.
        times: The start of each part where a group scales.
        movers: Who moved then, or None when it was the load.
        begins: The start of each play.
        steps: The steps it stood for.
    """

    rounds: int = 0
    times: list[float] = field(default_factory=list)
    movers: list[frozenset[Mover] | None] = field(default_factory=list)
    begins: list[float] = field(default_factory=list)
    steps: list[int] = field(default_factory=list)

    def without(self, pools: Collection[int], stations: Collection[int]) -> Others:
        """Return what the rest of the stack asks for, seen from a part of it."""
        mine = {
            *(("pool", p) for p in pools),
            *(("kept", p) for p in pools),
            *(("table", s) for s in stations),
        }
        hurries = [moving is None or not moving <= mine for moving in self.movers]
        return Others(self.rounds, self.times, hurries, list(accumulate(self.steps)), self.begins)


@dataclass(frozen=True, slots=True)
class Others:
    """The rest of a stack, for a part of it that is played by itself."""

    rounds: int
    times: list[float]
    hurries: list[bool]
    ends: list[int]
    begins: list[float]

    @property
    def scales(self) -> bool:
        """Whether steps are played in parts at all."""
        return bool(self.times)

    def hurry(self, now: float) -> bool:
        """Whether something else moved at that moment, so that parts were short."""
        n = bisect_right(self.times, now + _SMALL) - 1
        return n >= 0 and self.hurries[n]

    def most(self, now: float, n: int) -> int:
        """Return how many steps from step ``n`` on were played as one, or what was left of them."""
        k = bisect_right(self.begins, now + _SMALL) - 1
        return max(self.ends[k] - n, 1) if k >= 0 else 1
