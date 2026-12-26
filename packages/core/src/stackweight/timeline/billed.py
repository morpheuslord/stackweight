"""What is paid for while a simulation goes by in steps.

A group may add and remove instances at any moment of a step. :class:`Bill` is told how many are
paid for before each change, so the sum is right however long the steps are, and it keeps the
most there were at one moment: those that served in the step are among them.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

__all__ = ["Bill"]


@dataclass(slots=True)
class Bill:
    """Instance-seconds since they were last asked for."""

    most: float = 0.0
    total: float = 0.0
    until: float = -math.inf

    def pay(self, now: float, count: float, going: float = 0.0) -> bool:
        """Pay for the time until ``now``.

        Args:
            now: The moment.
            count: How many there have been since the last one.
            going: Instance-seconds of others that went meanwhile.

        Returns:
            Whether time has passed.
        """
        self.most = max(self.most, count)
        begin = self.until
        if now <= begin:
            return False
        self.until = now
        if begin > -math.inf:
            self.total += count * (now - begin) + going
        return True

    def take(self, count: float) -> tuple[float, float]:
        """Return the most and the sum, and start again with ``count``."""
        found = max(self.most, count), self.total
        self.most, self.total = count, 0.0
        return found
