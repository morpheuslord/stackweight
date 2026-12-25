"""Measure how long Stackweight takes on this machine, and how much memory prices take.

Usage: uv run python tools/measure_speed.py [snapshot.jsonl.gz ...]

Prints a Markdown table of the processor time of evaluations of synthetic stacks of 500 and
5,000 resources, of reading a Terraform stack of 5,000 resources, of loading the catalog and of
starting the command line. Give price snapshot files to measure loading them too. The figures
on the documentation's performance page come from this script.
"""

from __future__ import annotations

import argparse
import functools
import resource
import subprocess  # nosec B404  # runs this project's own command line
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packages" / "core" / "tests"))

from support.large import large_stack, quickest, write_terraform  # noqa: E402
from support.scenarios import scenario_prices  # noqa: E402
from support.synthetic_stack import synthetic_definitions  # noqa: E402

from stackweight.benchmarks.source import LibraryBenchmarks  # noqa: E402
from stackweight.catalog import Catalog  # noqa: E402
from stackweight.collector import collect_rarely  # noqa: E402
from stackweight.load.drivers import LoadInputs  # noqa: E402
from stackweight.parsers.base import ParseOptions  # noqa: E402
from stackweight.parsers.registry import parse_stack  # noqa: E402
from stackweight.pricing.snapshot_source import SnapshotPriceSource  # noqa: E402
from stackweight.scenario.evaluator import Evaluator  # noqa: E402
from stackweight.scenario.model import Scenario  # noqa: E402
from stackweight.timeline.profiles import parse_profile  # noqa: E402


def line(text: str) -> None:
    """Print ``text`` at once."""
    sys.stdout.write(f"{text}\n")
    sys.stdout.flush()


def row(what: str, seconds: float) -> None:
    """Print one line of the table."""
    line(f"| {what} | {seconds:.2f} s |")


def start(*arguments: str) -> float:
    """Return the processor time of one run of the command line, the least of three."""

    def used() -> float:
        now = resource.getrusage(resource.RUSAGE_CHILDREN)
        return now.ru_utime + now.ru_stime

    times = []
    for _ in range(3):
        before = used()
        command = [sys.executable, "-m", "stackweight", *arguments]
        subprocess.run(command, check=True, stdout=subprocess.DEVNULL)  # noqa: S603  # nosec B603
        times.append(used() - before)
    return min(times)


def main() -> None:
    """Measure and print."""
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    parser.add_argument("snapshots", nargs="*", type=Path, help="price snapshots, one per provider")
    given = parser.parse_args()
    line("| What | Processor time |\n|---|---|")
    row("Start the command line (`stackweight --help`)", start("--help"))
    took, catalog = quickest(Catalog.load_builtin, 1)
    row("Load the catalog, once per process", took)
    collect_rarely()  # as the command line and the evaluation workers do
    evaluator = Evaluator(catalog, scenario_prices(), LibraryBenchmarks.load_builtin())
    definitions = synthetic_definitions()
    plain = Scenario(name="x")
    day = Scenario(name="x", load_inputs=LoadInputs(load_profile=parse_profile("day:peak=2")))
    for resources in (500, 5000):
        stack = large_stack(resources)
        for name, scenario, sweep in (
            ("evaluate", plain, False),
            ("evaluate with the 20-point sweep", plain, True),
            ("evaluate with a 24 hour load profile", day, False),
        ):
            once = functools.partial(
                evaluator.evaluate, stack, scenario, definitions, with_sweep=sweep
            )
            took, _ = quickest(once)
            row(f"{resources:,} resources, {name}", took)
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder) / "stack"
        written = write_terraform(root, 5000)
        took, parsed = quickest(lambda: parse_stack(root, ParseOptions()), 2)
        if len(parsed.resources) != written:
            raise SystemExit(f"read {len(parsed.resources)} resources of {written}")
        row(f"Read {written:,} Terraform resources", took)
    if given.snapshots:
        before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        took, source = quickest(lambda: SnapshotPriceSource.load(given.snapshots), 1)
        megabytes = (resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - before) // 1024
        rows = sum(header.row_count for header in source.headers.values())
        row(f"Load {rows:,} prices ({', '.join(source.providers)}), {megabytes} MB more", took)


if __name__ == "__main__":
    main()
