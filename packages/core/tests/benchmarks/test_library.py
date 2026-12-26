from __future__ import annotations

from datetime import date
from pathlib import Path

import pytest
from typer.testing import CliRunner

from stackweight.benchmarks.library import library_issues, sources_markdown
from stackweight.benchmarks.model import BenchmarkEntry, SourceRef
from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.cli.app import app
from stackweight.load.operations import Dimension

REPO = Path(__file__).resolve().parents[4]
SOURCES = REPO / "docs" / "benchmarks" / "SOURCES.md"


@pytest.fixture(scope="module")
def library() -> LibraryBenchmarks:
    return LibraryBenchmarks.load_builtin()


def test_library_validates(library: LibraryBenchmarks) -> None:
    assert library.entries
    assert library_issues(library.entries) == []


def test_every_entry_has_source_and_date(library: LibraryBenchmarks) -> None:
    for entry in library.entries:
        assert entry.source.url is not None, entry.id
        assert entry.source.url.scheme == "https", entry.id
        assert date(2026, 1, 1) <= entry.source.retrieved <= date.today(), entry.id
        assert entry.method != "user_measured", entry.id
        assert "fixture" not in entry.id, entry.id


def test_sources_doc_is_current(library: LibraryBenchmarks) -> None:
    assert SOURCES.read_text(encoding="utf-8") == sources_markdown(library.entries), (
        "run: stackweight benchmarks validate --write-sources docs/benchmarks/SOURCES.md"
    )


def test_library_issues_flags_units_and_user_runs() -> None:
    entry = BenchmarkEntry(
        id="x.run",
        match={"provider": "aws", "type": "aws_db_instance"},
        dimension=Dimension.DB_WRITE_PER_S,
        capacity=10,
        unit="tps",
        method="user_measured",
        source=SourceRef(title="pgbench run", retrieved=date(2026, 12, 1)),
    )
    assert [m for _, m in library_issues([entry])] == [
        "user_measured entries belong to a project, not the library",
        "source.url is required in the library",
        "unit tps does not match ops/s",
    ]


def test_sources_markdown_escapes_and_formats() -> None:
    entry = BenchmarkEntry(
        id="x.formula",
        match={"provider": "aws", "type": "aws_instance"},
        dimension=Dimension.CPU_MS_PER_S,
        formula="spec.vcpu * 1000",
        unit="ms/s",
        method="derived",
        source=SourceRef(title="a | b", url="https://example.com/x", retrieved=date(2026, 1, 2)),
    )
    text = sources_markdown([entry])
    assert "`spec.vcpu * 1000` ms/s" in text
    assert "[a \\| b](https://example.com/x)" in text


def test_cli_validate_builtin_and_write_sources(tmp_path: Path) -> None:
    out = tmp_path / "SOURCES.md"
    r = CliRunner().invoke(app, ["benchmarks", "validate", "--write-sources", str(out)])
    assert r.exit_code == 0, r.output
    assert "benchmark library is valid" in r.stdout
    assert out.read_text(encoding="utf-8") == SOURCES.read_text(encoding="utf-8")


def test_cli_validate_reports_library_issues(tmp_path: Path) -> None:
    (tmp_path / "a.yaml").write_text(
        """
- id: x.run
  match: {provider: aws, type: aws_db_instance}
  dimension: db_write_per_s
  capacity: 10
  unit: ops/s
  method: user_measured
  source: {title: "pgbench run", retrieved: 2026-12-01}
""",
        encoding="utf-8",
    )
    r = CliRunner().invoke(app, ["benchmarks", "validate", "--dir", str(tmp_path)])
    assert r.exit_code == 0, r.stderr
    said = {message for _, message in library_issues(LibraryBenchmarks.load_dir(tmp_path).entries)}
    assert said == {
        "user_measured entries belong to a project, not the library",
        "source.url is required in the library",
    }


def test_a_folder_of_ones_own_still_needs_a_source_for_other_figures(tmp_path: Path) -> None:
    (tmp_path / "a.yaml").write_text(
        """
- id: x.read
  match: {provider: aws, type: aws_db_instance}
  dimension: db_write_per_s
  capacity: 10
  unit: ops/s
  method: vendor_documented
  source: {title: "A page", retrieved: 2026-12-01}
""",
        encoding="utf-8",
    )
    r = CliRunner().invoke(app, ["benchmarks", "validate", "--dir", str(tmp_path)])
    assert r.exit_code == 1
    assert "vendor_documented needs source.url" in r.stderr


def test_cli_validate_reports_load_errors(tmp_path: Path) -> None:
    (tmp_path / "a.yaml").write_text("- id: Bad Id\n", encoding="utf-8")
    r = CliRunner().invoke(app, ["benchmarks", "validate", "--dir", str(tmp_path)])
    assert r.exit_code == 1
    assert "problem(s) found" in r.stderr
