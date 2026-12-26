import argparse
import importlib.util
import json
import pathlib
import subprocess
import sys
import tomllib
from collections import Counter

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "tools" / "ci" / "shard_tests.py"
_spec = importlib.util.spec_from_file_location("shard_tests", SCRIPT)
assert _spec is not None and _spec.loader is not None
shard_tests = importlib.util.module_from_spec(_spec)
sys.modules["shard_tests"] = shard_tests
_spec.loader.exec_module(shard_tests)

WORKFLOW = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text())
TIMES = json.loads(shard_tests.TIMES.read_text())


def script(*arguments: str) -> subprocess.CompletedProcess[str]:
    command = [sys.executable, str(SCRIPT), *arguments]
    return subprocess.run(command, capture_output=True, text=True, check=False)


@pytest.mark.parametrize("suite", sorted(shard_tests.SUITES))
@pytest.mark.parametrize("parts", [1, 2, 3, 9, 16])
@pytest.mark.parametrize("times", [TIMES, {}], ids=["known times", "no times"])
def test_every_file_is_in_exactly_one_part(suite: str, parts: int, times: dict[str, float]) -> None:
    files = shard_tests.test_files(shard_tests.SUITES[suite])
    divided = shard_tests.divide(files, times, parts)
    assert len(divided) == parts
    assert Counter(file for part in divided for file in part) == Counter(files)
    assert all(divided)


def test_the_suites_hold_every_test_file_in_the_repository() -> None:
    settings = tomllib.loads((ROOT / "pyproject.toml").read_text())
    folders = [folder for suite in shard_tests.SUITES.values() for folder in suite.folders]
    assert sorted(folders) == sorted(settings["tool"]["pytest"]["ini_options"]["testpaths"])
    listed = subprocess.run(
        ["git", "ls-files", "*test_*.py", "*_test.py"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.split()
    names = [pathlib.PurePath(name) for name in listed if (ROOT / name).exists()]
    tracked = {
        str(name)
        for name in names
        if name.name.startswith("test_") or name.name.endswith("_test.py")
    }
    held = [name for suite in shard_tests.SUITES.values() for name in shard_tests.test_files(suite)]
    assert len(held) == len(set(held)), "a file is in two suites"
    assert tracked - set(held) == set()


def test_the_shards_that_the_script_prints_hold_every_file() -> None:
    printed: list[str] = []
    for shard in (1, 2, 3):
        found = script("list", "core", f"{shard}/3")
        assert found.returncode == 0, found.stderr
        printed += found.stdout.splitlines()
    assert sorted(printed) == shard_tests.test_files(shard_tests.SUITES["core"])


def test_the_processes_of_all_shards_run_every_part_once() -> None:
    ran = [part for shard in (1, 2, 3) for part in shard_tests.parts_of(shard, 4)]
    assert ran == list(range(1, 13))


def test_parts_take_about_as_long() -> None:
    times = {f"test_{n}.py": float(n) for n in range(1, 41)}
    sums = [sum(times[f] for f in part) for part in shard_tests.divide(times, times, 4)]
    assert max(sums) - min(sums) <= 2


def test_files_without_a_time_are_spread_evenly() -> None:
    times = {"test_long.py": 30.0, "test_usual.py": 2.0, "test_other.py": 2.0}
    new = {f"test_new_{n}.py" for n in range(28)}
    divided = shard_tests.divide([*times, *new], times, 3)
    others = [part for part in divided if "test_long.py" not in part]
    assert [len(new & set(part)) for part in others] in ([14, 14], [15, 13], [13, 15])


@pytest.mark.parametrize("text", ["0/3", "4/3", "1", "a/b", "1/0", "-1/3"])
def test_a_shard_that_does_not_exist_is_refused(text: str) -> None:
    with pytest.raises(argparse.ArgumentTypeError):
        shard_tests.shard_of(text)


def test_times_are_added_up_per_file() -> None:
    lines = [
        "1.50s call     tests/repo/test_a.py::test_one[x::y]\n",
        "0.25s setup    tests/repo/test_a.py::test_one[x::y]\n",
        "2.00s teardown tests/repo/test_b.py::TestB::test_two\n",
        "3 passed in 9.00s\n",
    ]
    assert shard_tests.times_in(lines) == {"tests/repo/test_a.py": 1.75, "tests/repo/test_b.py": 2}


def test_a_shard_without_coverage_fails_the_floor(
    tmp_path: pathlib.Path, capsys: pytest.CaptureFixture[str]
) -> None:
    for part in (1, 3):
        shard_tests.data_file(tmp_path, "core", part, 3).write_bytes(b"")
    assert shard_tests.combine("core", 3, tmp_path) == 1
    assert "no coverage from core-2-of-3.coverage" in capsys.readouterr().err


def example(folder: pathlib.Path, body: str) -> pathlib.Path:
    """Write a repository with one package and two test files."""
    (folder / "sample_package.py").write_text("def twice(n):\n    return 2 * n\n")
    (folder / "tests").mkdir()
    (folder / "tests" / "test_a.py").write_text(
        "import sample_package\n\n\ndef test_twice():\n    assert sample_package.twice(2) == 4\n"
    )
    (folder / "tests" / "test_b.py").write_text(f"def test_other():\n    {body}\n")
    return folder


@pytest.mark.parametrize(
    ("body", "floor", "ran", "held"),
    [("pass", 100, 0, 0), ("pass", 101, 0, 1), ("raise ValueError", 100, 1, 0)],
    ids=["passes", "under the floor", "one part fails"],
)
def test_parts_run_beside_each_other_and_join(
    tmp_path: pathlib.Path,
    monkeypatch: pytest.MonkeyPatch,
    body: str,
    floor: int,
    ran: int,
    held: int,
) -> None:
    root = example(tmp_path, body)
    suite = shard_tests.Suite(("tests",), "sample_package", floor)
    monkeypatch.setattr(shard_tests, "ROOT", root)
    monkeypatch.setattr(shard_tests, "TIMES", root / "times.json")
    (root / "times.json").write_text("{}")
    monkeypatch.setattr(
        shard_tests, "test_files", lambda _suite: ["tests/test_a.py", "tests/test_b.py"]
    )
    monkeypatch.setitem(shard_tests.SUITES, "core", suite)
    monkeypatch.setenv("PYTHONPATH", str(root))
    data = root / "data"
    assert shard_tests.run("core", (1, 1), 2, data, False, ["-m", "not perf"]) == ran
    assert {path.name for path in data.iterdir()} == {
        "core-1-of-2.coverage",
        "core-2-of-2.coverage",
    }
    assert shard_tests.combine("core", 2, data) == held


def test_the_workflow_runs_every_shard_and_waits_for_all() -> None:
    shards = int(WORKFLOW["env"]["CORE_SHARDS"])
    tests, floor = WORKFLOW["jobs"]["test-core"], WORKFLOW["jobs"]["test-core-coverage"]
    assert tests["strategy"]["matrix"]["shard"] == list(range(1, shards + 1))
    assert f"of {shards} " in tests["name"]
    assert tests["strategy"]["matrix"]["python"] == floor["strategy"]["matrix"]["python"]
    assert floor["needs"] == "test-core"
    assert floor["if"] == "${{ !cancelled() }}", "a failed shard must not skip this job"
