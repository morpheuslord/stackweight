"""Callers that try again after a failure, and how long they wait before they do.

Each failed attempt goes into a group of callers that wait. The waits average ``backoff`` and are
spread like the gaps between random arrivals, as clients that add jitter do, so of the callers
waiting at the start of a step a share of ``1 - exp(-step / backoff)`` is back within it. At a
steady share of failures ``f`` this gives the ``1 + f + f^2 ...`` attempts per request that every
client with that many retries makes; the wait decides how soon they come, and how long they
go on once the cause is gone.
"""

from __future__ import annotations

import math
from typing import Final

__all__ = ["Retries"]

_NOBODY: Final = 1e-9
"""So few callers are none. Shares of what is left never add up to all of it, and after an hour
without load a rate that small is too close to zero to divide by."""


class Retries:
    """The callers of every action who wait to try again.

    Args:
        actions: How many actions there are.
        most: How many times a caller tries again.
        backoff_s: The average wait before each retry.
    """

    def __init__(self, actions: int, most: int, backoff_s: float) -> None:
        """Start with nobody waiting."""
        self.most = most
        self.backoff_s = backoff_s
        self._waiting = [[0.0] * most for _ in range(actions)]
        self._coming = [[0.0] * (most + 1) for _ in range(actions)]

    def attempts(self, action: int, rate: float, step: float) -> float:
        """Return the attempts a second of a step in which ``rate`` new requests arrive."""
        coming, waiting = self._coming[action], self._waiting[action]
        coming[0] = rate
        back = 1 - math.exp(-step / self.backoff_s) if self.backoff_s > 0 else 1.0
        for k, count in enumerate(waiting):
            coming[k + 1] = count * back / step
            left = count - count * back
            waiting[k] = left if left > _NOBODY else 0.0
        return math.fsum(coming)

    def failed(self, action: int, share: float, step: float) -> None:
        """Send the callers of the last step's failures to wait for their next try."""
        coming, waiting = self._coming[action], self._waiting[action]
        for k in range(self.most):
            waiting[k] += coming[k] * share * step
