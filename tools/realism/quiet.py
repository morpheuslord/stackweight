"""Tell whether a machine is quiet enough to measure on.

A run on a machine that others use measures them as well. Three signs give it away, and each can
be read while the system under test runs: CPU time that somebody else got, time the hypervisor
took away, and a fixed piece of work that takes longer than it once did.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Final

__all__ = ["Noise", "Watch", "settle"]

STEALS: Final = 0.01
"""More than this share of a CPU taken away by the hypervisor disturbs a run."""
OTHERS: Final = 0.15
"""The same for programs that are not part of the measurement, in CPUs."""
SLOWER: Final = 1.08
"""A fixed piece of work that takes this much longer than at its best shows a shared core."""
_STAT: Final = Path("/proc/stat")
_ROUNDS: Final = 60_000


def _ticks() -> tuple[float, float]:
    """Return the CPU time used by everybody and the time stolen, in ticks."""
    fields = [int(x) for x in _STAT.read_text(encoding="ascii").split("\n", 1)[0].split()[1:]]
    user, nice, system, _idle, _wait, irq, soft, steal = fields[:8]
    return user + nice + system + irq + soft, steal


def _piece() -> float:
    begin = time.perf_counter()
    total = 0
    for n in range(_ROUNDS):
        total += n & 7
    return time.perf_counter() - begin


@dataclass(frozen=True)
class Noise:
    """What disturbed a run.

    Attributes:
        others: CPUs that programs outside the measurement used.
        stolen: CPUs the hypervisor took away.
        slower: Time of a fixed piece of work over its best.
        late_ms: How late the load generator started its requests.
    """

    others: float
    stolen: float
    slower: float
    late_ms: float = 0.0

    @property
    def reasons(self) -> list[str]:
        """Why the run should not count; empty when it should."""
        found = []
        if self.others > OTHERS:
            found.append(f"other programs used {self.others:.2f} CPUs")
        if self.stolen > STEALS:
            found.append(f"the hypervisor took {self.stolen:.2f} CPUs away")
        if self.slower > SLOWER:
            found.append(f"a fixed piece of work took {self.slower:.0%} of its best time")
        if self.late_ms > 5:
            found.append(f"the load generator was {self.late_ms:.0f} ms late")
        return found


class Watch:
    """Compares the machine before and after a run."""

    def __init__(self, hertz: float = 100.0) -> None:
        """Learn how fast a fixed piece of work can be."""
        self.hertz = hertz
        self.best = min(_piece() for _ in range(20))
        self._begin = (0.0, 0.0, 0.0)

    def begin(self) -> None:
        """Note where the counters stand."""
        used, stolen = _ticks()
        self._begin = (time.monotonic(), used, stolen)

    def end(self, own_s: float, late_ms: float = 0.0) -> Noise:
        """Return what happened since :meth:`begin`.

        Args:
            own_s: CPU seconds that the measurement itself used, containers and generator.
            late_ms: How late the load generator was.
        """
        now, used, stolen = time.monotonic(), *_ticks()
        begun, used_before, stolen_before = self._begin
        lasted = max(now - begun, 1e-3)
        others = ((used - used_before) / self.hertz - own_s) / lasted
        pieces = sorted(_piece() for _ in range(5))
        return Noise(
            max(others, 0.0),
            (stolen - stolen_before) / self.hertz / lasted,
            pieces[2] / self.best,
            late_ms,
        )


def settle(watch: Watch, seconds: float = 3.0) -> Noise:
    """Look at the machine with nothing running and return what else is going on."""
    watch.begin()
    before = time.process_time()
    time.sleep(seconds)
    return watch.end(time.process_time() - before)
