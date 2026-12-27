"""Compare the load model with a simulator over many random systems of every shape.

Run it from the repository, with the tests' helpers on the path:

    PYTHONPATH=packages/core/tests uv run python tools/realism/simulated.py --systems 300

Playing the requests takes most of the time. ``--keep`` stores what was counted, so a change of
the model is judged again in a minute.
"""

from __future__ import annotations

import argparse
import json
import multiprocessing
import sys
from pathlib import Path
from typing import Any, Final

from support.comparing import Compared, compare, compare_spike, counted, counted_spike, table
from support.shapes import SHAPES
from support.spikes import SPIKES

_REQUESTS: Final = {"mixed": 80_000, "replicas": 40_000, "workers": 40_000}
_USUAL: Final = 25_000


def _play(job: tuple[str, int]) -> dict[str, Any]:
    kind, seed = job
    if kind in SPIKES:
        return counted_spike(kind, seed)
    return counted(kind, seed, _REQUESTS.get(kind, _USUAL))


def _judge(data: dict[str, Any]) -> Compared:
    if data["kind"] in SPIKES:
        return compare_spike(data)
    # Kinds of requests are numbers; JSON makes them text.
    data["runs"] = [({int(k): v for k, v in run[0].items()}, *run[1:]) for run in data["runs"]]
    return compare(data)


def main() -> int:
    """Play, compare and print two tables."""
    parser = argparse.ArgumentParser(description=__doc__.partition("\n")[0])
    parser.add_argument("--systems", type=int, default=300, help="random systems of each shape")
    parser.add_argument("--from", dest="first", type=int, default=0, help="the first seed")
    parser.add_argument("--shapes", default=",".join([*SHAPES, *SPIKES]))
    parser.add_argument("--processes", type=int, default=2)
    parser.add_argument("--keep", type=Path, help="a folder for what was counted")
    parser.add_argument("--play-only", action="store_true", help="count, don't compare")
    given = parser.parse_args()
    if given.keep:
        given.keep.mkdir(parents=True, exist_ok=True)
    rows: list[tuple[str, list[str]]] = []
    with multiprocessing.Pool(given.processes) as pool:
        for kind in given.shapes.split(","):
            kept = given.keep / f"{kind}.json" if given.keep else None
            if kept is not None and kept.exists():
                played = json.loads(kept.read_text(encoding="utf-8"))
            else:
                seeds = range(given.first, given.first + given.systems)
                jobs = [(kind, seed) for seed in seeds]
                played = pool.map(_play, jobs, chunksize=2)
                if kept is not None:
                    kept.write_text(json.dumps(played), encoding="utf-8")
            if given.play_only:
                continue
            judged = pool.map(_judge, played, chunksize=8)
            rows.append((kind, table(judged, spike=kind in SPIKES)))
            if kind not in SPIKES:
                for name, part in (
                    (f"{kind}, up to 80% busy", [j for j in judged if j.use <= 0.8]),
                    (f"{kind}, over 80% busy", [j for j in judged if j.use > 0.8]),
                ):
                    if part:
                        rows.append((name, table(part)))
    steady = ["Shape", "Systems", "Average", "Median", "95th", "99th", "Most it carries",
              "First limit right", "Two runs apart"]  # fmt: skip
    jumps = ["Shape", "Systems", "Same verdict", "Failed, points", "Worst average",
             "Back to normal, s", "Instances"]  # fmt: skip
    for head, wanted in ((steady, SHAPES), (jumps, SPIKES)):
        lines = [r for r in rows if r[0].partition(",")[0] in wanted]
        if lines:
            cells = [head, ["---"] * len(head), *([name, *cells] for name, cells in lines)]
            sys.stdout.write("\n" + "".join(f"| {' | '.join(row)} |\n" for row in cells))
    return 0


if __name__ == "__main__":
    sys.exit(main())
