"""Say again and again how long a fixed piece of work takes on one CPU.

It runs beside a measured machine, on the same CPU, and needs 2% of it. The CPU time of the piece
says how fast the CPU is at that moment, whoever else wants it.
"""

from __future__ import annotations

import os
import sys
import time

EVERY_S = 0.05
_ROUNDS = range(20_000)


def main(cpu: int) -> None:
    """Print when a piece was done and the milliseconds it took, until the reader goes away."""
    os.sched_setaffinity(0, {cpu})
    while True:
        begin, total = time.thread_time(), 0
        for n in _ROUNDS:
            total += n & 7
        took = (time.thread_time() - begin) * 1000
        sys.stdout.write(f"{time.perf_counter()} {took}\n")
        sys.stdout.flush()
        time.sleep(EVERY_S)


if __name__ == "__main__":
    main(int(sys.argv[1]))
