"""How fast the machines of a system are, moment by moment.

A virtual machine drops to half its speed for a second or two, many times in a minute. A database
that is 65% full on average is over its limit meanwhile, and its answers take half as long again as
at a steady 65%. So the speed is measured while a load is played, by a small piece of work on the
same CPU (``probe.py``), and the prediction is asked for with those speeds.
"""

from __future__ import annotations

import shutil
import statistics
import subprocess  # nosec B404  # runs a program of this folder
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from itertools import pairwise
from pathlib import Path
from types import TracebackType
from typing import Final, Self

__all__ = ["Pace", "Sampler", "Speed", "slow_spells", "speeds"]

STEP_S: Final = 0.5
"""How often the CPU time is read, and the shortest time for which there is a speed."""
SLOW: Final = 1.05
"""What takes less than this times the usual CPU time is as fast as usual."""
_PROBE: Final = Path(__file__).with_name("probe.py")


@dataclass(frozen=True)
class Pace:
    """A while in which a machine is slower than usual.

    Attributes:
        begin: Seconds since the start of the run.
        end: The same.
        times: How many times as long the same work takes.
    """

    begin: float
    end: float
    times: float


@dataclass(frozen=True)
class Speed:
    """How fast one machine was during a run.

    Attributes:
        spells: When it was slower than usual.
        share: CPU time at the usual speed over the CPU time it took.
    """

    spells: list[Pace]
    share: float


class Sampler:
    """Reads the CPU time and the speed of machines while a load is played."""

    def __init__(self, read: Mapping[str, Callable[[], float]], cpus: Mapping[str, int]) -> None:
        """Remember what to read; ``with`` starts it.

        Args:
            read: Returns the CPU milliseconds that a machine has used, by its name.
            cpus: The CPU each runs on.
        """
        self.read, self.cpus = read, cpus
        self.seen: list[tuple[float, dict[str, float]]] = []
        self.pieces: dict[str, list[tuple[float, float]]] = {}
        self._folder = Path()
        self._probes: dict[str, subprocess.Popen[bytes]] = {}
        self._done = threading.Event()
        self._thread = threading.Thread(target=self._watch, daemon=True)

    def _look(self) -> None:
        self.seen.append((time.perf_counter(), {name: get() for name, get in self.read.items()}))

    def _watch(self) -> None:
        while not self._done.wait(STEP_S):
            self._look()

    def __enter__(self) -> Self:
        """Start reading."""
        self._folder = Path(tempfile.mkdtemp(prefix="swr-"))
        for name, cpu in self.cpus.items():
            with (self._folder / name).open("wb") as out:
                self._probes[name] = subprocess.Popen(  # noqa: S603  # nosec B603
                    [sys.executable, "-I", str(_PROBE), str(cpu)], stdout=out
                )
        self._look()
        self._thread.start()
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        value: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        """Read once more and stop."""
        self._done.set()
        self._thread.join()
        self._look()
        for name, probe in self._probes.items():
            probe.terminate()
            probe.wait()
            lines = (self._folder / name).read_text(encoding="ascii").splitlines()
            pairs = [line.split() for line in lines]
            self.pieces[name] = [(float(p[0]), float(p[1])) for p in pairs if len(p) == 2]
        shutil.rmtree(self._folder)


def speeds(
    seen: Sequence[tuple[float, float]], pieces: Sequence[tuple[float, float]], idle: float
) -> Speed:
    """Return when a machine was slow and what that cost.

    Args:
        seen: When its CPU time was read, in seconds since the start of the run, and what it was.
        pieces: When a piece of work was done beside it, and how long that took.
        idle: CPU milliseconds a second that are used with nothing to do.
    """
    if len(pieces) < 10:
        return Speed([], 1.0)
    quick = statistics.quantiles((took for _, took in pieces), n=5)[0]
    # Without the slow spells; the pieces differ by a few percent by themselves.
    usual = statistics.median(took for _, took in pieces if took < 1.3 * quick)
    found: list[Pace] = []
    used = needed = 0.0
    at = 0
    for (begin, before), (end, after) in pairwise(seen):
        while at < len(pieces) and pieces[at][0] < begin:
            at += 1
        last = at
        while last < len(pieces) and pieces[last][0] < end:
            last += 1
        here = [took for _, took in pieces[at:last]]
        # What gets done in the time adds up, not the time a piece takes.
        times = max(statistics.harmonic_mean(here) / usual, 1.0) if here else 1.0
        spent = max(after - before - idle * (end - begin), 0.0)
        used, needed = used + spent, needed + spent / times
        found.append(Pace(begin, end, times))
    return Speed(slow_spells(found), needed / used if used > 0 else 1.0)


def slow_spells(found: Sequence[Pace]) -> list[Pace]:
    """Join the moments that are about as slow, and leave out those at the usual speed."""
    out: list[Pace] = []
    for one in found:
        if one.times < SLOW:
            continue
        if out and abs(out[-1].end - one.begin) < 1e-6 and 0.9 < one.times / out[-1].times < 1.1:
            before = out[-1]
            first, second = before.end - before.begin, one.end - one.begin
            times = (before.times * first + one.times * second) / (first + second)
            out[-1] = Pace(before.begin, one.end, times)
        else:
            out.append(one)
    return out
