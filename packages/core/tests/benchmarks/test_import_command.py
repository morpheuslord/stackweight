"""``stackweight benchmarks import`` and the figures it leaves for ``--benchmarks``."""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from click.testing import Result
from support.estimating import resource
from typer.testing import CliRunner

from stackweight.benchmarks.importers import IMPORTERS, parse_pgbench
from stackweight.benchmarks.source import (
    LayeredBenchmarks,
    LibraryBenchmarks,
    benchmarks_in,
    load_entries,
)
from stackweight.cli.app import app
from stackweight.cli.benchmarks_cmd import Tool
from stackweight.load.operations import Dimension

OUTPUTS = Path(__file__).parents[1] / "fixtures/benchmarks/outputs"
TESTED = {"provider": "aws", "type": "aws_db_instance", "instance_class": "db.t4g.medium"}
MATCH = [text for key, value in TESTED.items() for text in ("--match", f"{key}={value}")]
DAY = ("--date", "2026-12-20")


def bring(tool: str, results: Path, out: Path, *more: str) -> Result:
    args = ["benchmarks", "import", tool, str(results), "--out", str(out), *MATCH, *DAY, *more]
    return CliRunner().invoke(app, args)


def test_every_tool_that_can_be_read_can_be_named() -> None:
    assert {tool.value for tool in Tool} == set(IMPORTERS)


@pytest.mark.parametrize(
    ("tool", "name"),
    [
        ("pgbench", "pgbench_tpcb.txt"),
        ("sysbench", "sysbench_oltp_read_write.txt"),
        ("k6", "k6_summary_export.json"),
        ("jmeter", "jmeter_results.jtl.csv"),
    ],
)
def test_the_command_writes_what_the_importer_reads(tool: str, name: str, tmp_path: Path) -> None:
    out = tmp_path / "own/measured.yaml"
    done = bring(tool, OUTPUTS / name, out)
    assert done.exit_code == 0, done.output
    want = IMPORTERS[tool]((OUTPUTS / name).read_text(), TESTED, date(2026, 12, 20))
    assert load_entries(out.read_text()) == want
    checked = CliRunner().invoke(app, ["benchmarks", "validate", "--dir", str(out.parent)])
    assert checked.exit_code == 0, checked.output


def test_the_same_run_replaces_itself_and_others_stay(tmp_path: Path) -> None:
    out = tmp_path / "measured.yaml"
    run = OUTPUTS / "pgbench_tpcb.txt"
    assert "2 new, 2 in all" in bring("pgbench", run, out).stdout
    assert "2 new, 2 in all" in bring("pgbench", run, out).stdout
    assert "2 new, 4 in all" in bring("pgbench", run, out, "--match", "multi_az=true").stdout
    assert load_entries(out.read_text())[-1].match["multi_az"] is True


def test_what_was_measured_goes_before_the_library_as_in_a_project(tmp_path: Path) -> None:
    run = OUTPUTS / "pgbench_tpcb.txt"
    assert bring("pgbench", run, tmp_path / "measured.yaml").exit_code == 0
    shipped = LibraryBenchmarks.load_builtin()
    project = LayeredBenchmarks(parse_pgbench(run.read_text(), TESTED, date(2026, 12, 20)), shipped)
    own = benchmarks_in(tmp_path)
    small = resource(
        "aws_db_instance.a", attrs={"instance_class": "db.t4g.medium", "engine": "postgres"}
    )
    other = resource(
        "aws_db_instance.b", attrs={"instance_class": "db.r6g.large", "engine": "postgres"}
    )
    for dimension in Dimension:
        for one in (small, other):
            got = own.capacity(one, dimension, None)
            assert got == project.capacity(one, dimension, None)
            if one is other:
                assert got == shipped.capacity(one, dimension, None)
    measured = own.capacity(small, Dimension.DB_WRITE_PER_S, None)
    assert measured is not None
    assert measured != shipped.capacity(small, Dimension.DB_WRITE_PER_S, None)


def test_results_that_cannot_be_read_are_said(tmp_path: Path) -> None:
    out = tmp_path / "measured.yaml"
    done = bring("k6", OUTPUTS / "pgbench_tpcb.txt", out)
    assert done.exit_code == 1
    assert "error: the k6 summary is not valid JSON" in done.stderr
    done = bring("pgbench", OUTPUTS / "pgbench_tpcb.txt", out, "--match", "size")
    assert done.exit_code == 2
    assert not out.exists()
