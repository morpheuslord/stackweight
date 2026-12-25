"""Run the test matrices of the load model and print one line for each combination.

PYTHONPATH=packages/core/tests uv run python tools/realism/matrix.py --matrix load
"""

from __future__ import annotations

import argparse
import multiprocessing
import sys
from typing import Final

from support import load_matrix, system_matrix
from support.matrix import Case, Outcome, judged

_MATRICES: Final = {"load": load_matrix.cases, "system": system_matrix.cases}


def _run(job: tuple[str, str, int, int]) -> Outcome:
    matrix, name, requests, runs = job
    return judged(next(c for c in _cases(matrix, requests, runs) if c.name == name))


def _cases(matrix: str, requests: int, runs: int) -> list[Case]:
    return _MATRICES[matrix](requests, runs)


def main() -> int:
    """Run them all; the exit code is 1 when one misses."""
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0])
    parser.add_argument("--matrix", choices=_MATRICES, default="load")
    parser.add_argument("--requests", type=int, default=40_000, help="requests played in a run")
    parser.add_argument("--runs", type=int, default=4)
    parser.add_argument("--only", default="", help="names that hold this text")
    parser.add_argument("--processes", type=int, default=2)
    parser.add_argument("--verbose", action="store_true", help="every check, not only what missed")
    given = parser.parse_args()
    jobs = [
        (given.matrix, case.name, given.requests, given.runs)
        for case in _cases(given.matrix, given.requests, given.runs)
        if given.only in case.name
    ]
    missed = 0
    with multiprocessing.Pool(given.processes) as pool:
        for found in pool.imap(_run, jobs):
            missed += not found.ok
            shown = found.checks if given.verbose else found.missed
            why = found.error or "; ".join(str(c) for c in shown) or f"{len(found.checks)} checks"
            sys.stdout.write(f"| {found.name} | {'pass' if found.ok else 'miss'} | {why} |\n")
            sys.stdout.flush()
    sys.stdout.write(f"\n{len(jobs) - missed} of {len(jobs)} pass\n")
    return int(missed > 0)


if __name__ == "__main__":
    sys.exit(main())
