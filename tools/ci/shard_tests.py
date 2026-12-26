"""Run the tests of one suite in parts beside each other, on several runners and processes.

``shard_tests.py list SUITE SHARD/SHARDS``
    prints the test files of one shard.
``shard_tests.py run SUITE SHARD/SHARDS [--processes N] [--coverage DIR] [--record] [-- ARGS]``
    runs a shard in N processes of ``pytest ARGS`` and exits 1 when one of them fails.
    ``--coverage`` writes one data file per process to DIR.
    ``--record`` puts the times into ``test_times.json``.
``shard_tests.py coverage SUITE SHARDS [--processes N] --coverage DIR``
    combines the data files of all shards and holds the suite's floor. A missing file is a failure.

Every test file of a suite is in exactly one part, whether its time is known or not, so the list of
times only decides how even the parts are. How to refresh it is in README.md beside this file.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import re
import statistics
import subprocess  # nosec B404  # runs pytest and coverage on this repository
import sys
import threading
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TIMES = Path(__file__).with_name("test_times.json")
DURATION = re.compile(r"^\s*(\d+(?:\.\d+)?)s (?:call|setup|teardown)\s+(\S+?\.py)::")


@dataclasses.dataclass(frozen=True)
class Suite:
    """Tests that share a coverage floor."""

    folders: tuple[str, ...]
    package: str
    floor: int


SUITES = {
    "core": Suite(("packages/core/tests", "tests"), "stackweight", 90),
    "server": Suite(("apps/server/tests",), "stackweight_server", 85),
}


def test_files(suite: Suite, root: Path = ROOT) -> list[str]:
    """Return every test file of a suite, relative to the repository."""
    found = {
        path.relative_to(root).as_posix()
        for folder in suite.folders
        for path in (root / folder).rglob("*.py")
        if path.name.startswith("test_") or path.name.endswith("_test.py")
    }
    return sorted(found)


def divide(files: Iterable[str], times: Mapping[str, float], parts: int) -> list[list[str]]:
    """Divide files into parts that take about as long: the longest first, to the emptiest part.

    A file without a known time counts as a usual one.
    """
    names = sorted(set(files))
    known = [times[name] for name in names if name in times]
    usual = statistics.median(known) if known else 1.0
    weights = {name: times.get(name, usual) for name in names}
    filled: list[list[str]] = [[] for _ in range(parts)]
    totals = [0.0] * parts
    for name in sorted(names, key=lambda name: (-weights[name], name)):
        emptiest = min(range(parts), key=lambda part: (totals[part], len(filled[part]), part))
        filled[emptiest].append(name)
        totals[emptiest] += weights[name]
    return [sorted(part) for part in filled]


def shard_of(text: str) -> tuple[int, int]:
    """Read ``2/3`` as shard 2 of 3."""
    match = re.fullmatch(r"(\d+)/(\d+)", text)
    if match is None or not 1 <= int(match[1]) <= int(match[2]):
        raise argparse.ArgumentTypeError(f"{text} is not a shard such as 1/3")
    return int(match[1]), int(match[2])


def parts_of(shard: int, processes: int) -> range:
    """Return the numbers, from 1, of the parts that the processes of a shard run."""
    return range((shard - 1) * processes + 1, shard * processes + 1)


def data_file(folder: Path, suite: str, part: int, parts: int) -> Path:
    """Return where a part keeps its coverage data."""
    return folder / f"{suite}-{part}-of-{parts}.coverage"


def times_in(lines: Iterable[str]) -> dict[str, float]:
    """Add up the lines of ``pytest --durations=0`` per test file."""
    found: defaultdict[str, float] = defaultdict(float)
    for line in lines:
        if match := DURATION.match(line):
            found[match[2]] += float(match[1])
    return dict(found)


class Part(threading.Thread):
    """One pytest process, whose output is shown line by line behind its number."""

    def __init__(self, number: int, arguments: Sequence[str], environment: dict[str, str]) -> None:
        """Prepare a run of pytest with the arguments."""
        super().__init__()
        self.number = number
        self.command = [sys.executable, "-m", "pytest", "-q", *arguments]
        self.environment = environment
        self.lines: list[str] = []
        self.code = 1

    def run(self) -> None:
        """Run pytest to its end and keep its output and exit code."""
        with subprocess.Popen(  # noqa: S603  # nosec B603
            self.command,
            cwd=ROOT,
            env=self.environment,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            encoding="utf-8",
            errors="replace",
        ) as process:
            for line in process.stdout or ():
                self.lines.append(line)
                sys.stdout.write(f"[{self.number}] {line}")
                sys.stdout.flush()
        self.code = process.returncode


def known_times() -> dict[str, float]:
    """Return the seconds each test file took when it was measured."""
    found: dict[str, float] = json.loads(TIMES.read_text(encoding="utf-8"))
    return found


def record_times(started: Iterable[Part]) -> None:
    """Put the times that pytest printed into the list, and leave out files that are gone."""
    times = known_times()
    for part in started:
        times |= {file: round(seconds, 1) for file, seconds in times_in(part.lines).items()}
    kept = {file: times[file] for suite in SUITES.values() for file in test_files(suite)
            if file in times}  # fmt: skip
    TIMES.write_text(json.dumps(kept, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def run(
    name: str,
    shard: tuple[int, int],
    processes: int,
    coverage: Path | None,
    record: bool,
    extra: Sequence[str],
) -> int:
    """Run the parts of a shard beside each other and return 1 if one of them failed."""
    parts = shard[1] * processes
    divided = divide(test_files(SUITES[name]), known_times(), parts)
    if not all(divided):
        sys.stderr.write(f"{parts} parts are more than there are test files\n")
        return 1
    started = []
    for number in parts_of(shard[0], processes):
        arguments = [*divided[number - 1], *extra, *(["--durations=0"] if record else [])]
        environment = dict(os.environ)
        if coverage is not None:
            coverage.mkdir(parents=True, exist_ok=True)
            arguments += [f"--cov={SUITES[name].package}", "--cov-report="]
            environment["COVERAGE_FILE"] = str(data_file(coverage.resolve(), name, number, parts))
        started.append(Part(number, arguments, environment))
    for part in started:
        part.start()
    for part in started:
        part.join()
    for part in started:
        last = part.lines[-1].strip() if part.lines else "no output"
        sys.stdout.write(f"part {part.number} of {parts}: exit {part.code}, {last}\n")
    if any(part.code for part in started):
        return 1
    if record:
        record_times(started)
    return 0


def combine(name: str, parts: int, folder: Path) -> int:
    """Combine the coverage of all parts and return 1 if one is missing or the floor isn't met."""
    expected = [data_file(folder, name, part, parts) for part in range(1, parts + 1)]
    missing = [path.name for path in expected if not path.is_file()]
    if missing:
        sys.stderr.write(f"no coverage from {', '.join(missing)}: that part did not finish\n")
        return 1
    suite = SUITES[name]
    environment = os.environ | {"COVERAGE_FILE": str((folder / f"{name}.coverage").resolve())}
    for arguments in (
        ["combine", "--keep", *(str(path.resolve()) for path in expected)],
        ["report", f"--fail-under={suite.floor}"],
    ):
        command = [sys.executable, "-m", "coverage", *arguments]
        done = subprocess.run(  # noqa: S603  # nosec B603
            command, cwd=ROOT, env=environment, check=False
        )
        if done.returncode != 0:
            return 1
    return 0


def _options(arguments: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run tests in parts beside each other.")
    commands = parser.add_subparsers(dest="command", required=True)
    listed, ran, held = (commands.add_parser(name) for name in ("list", "run", "coverage"))
    for sub in (listed, ran, held):
        sub.add_argument("suite", choices=sorted(SUITES))
    for sub in (listed, ran):
        sub.add_argument("shard", type=shard_of)
    held.add_argument("shards", type=int)
    for sub in (ran, held):
        sub.add_argument("--processes", type=int, default=1)
        sub.add_argument("--coverage", type=Path, required=sub is held)
    ran.add_argument("--record", action="store_true")
    return parser.parse_args(arguments)


def main(argv: Sequence[str]) -> int:
    """Run the command in ``argv``; what follows ``--`` goes to pytest."""
    cut = argv.index("--") if "--" in argv else len(argv)
    given, extra = _options(argv[:cut]), argv[cut + 1 :]
    if given.command == "list":
        number, shards = given.shard
        files = divide(test_files(SUITES[given.suite]), known_times(), shards)[number - 1]
        sys.stdout.write("".join(f"{file}\n" for file in files))
        return 0
    if given.command == "coverage":
        return combine(given.suite, given.shards * given.processes, given.coverage)
    return run(given.suite, given.shard, given.processes, given.coverage, given.record, extra)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
