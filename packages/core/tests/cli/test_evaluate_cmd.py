"""``stackweight evaluate``: a stack, prices and load definitions in, cost and load out.

Regenerate the golden with ``pytest --update-golden``.
"""

import json
from pathlib import Path

import pytest
from support.fixture_snapshot import (
    DATING_APP_STACK,
    FIXTURES,
    REALISTIC_DEFINITIONS,
    REALISTIC_TERRAFORM,
    dating_app_snapshot,
    realistic_snapshot,
)
from typer.testing import CliRunner

from stackweight.cli.app import app
from stackweight.estimate.model import ResourceState

PARSED = DATING_APP_STACK / "expected.parsed.json"
DEFINITIONS = FIXTURES / "definitions" / "dating_app.yaml"
BENCHMARKS = FIXTURES / "benchmarks"
GOLDEN = FIXTURES / "definitions" / "dating_app.expected.evaluation.json"


def run(*args: str):
    return CliRunner().invoke(app, ["evaluate", *args])


@pytest.fixture(scope="module")
def snapshot(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return dating_app_snapshot(tmp_path_factory.mktemp("prices"))


def base(snapshot: Path, *extra: str) -> list[str]:
    return [
        str(PARSED),
        "--prices",
        str(snapshot),
        "--definitions",
        str(DEFINITIONS),
        "--benchmarks",
        str(BENCHMARKS),
        *extra,
    ]


def test_json_output_matches_the_golden_evaluation(
    snapshot: Path, request: pytest.FixtureRequest
) -> None:
    result = run(*base(snapshot, "--format", "json"))
    assert result.exit_code == 0, result.output
    if request.config.getoption("--update-golden"):
        GOLDEN.write_text(result.stdout, encoding="utf-8")
    assert result.stdout == GOLDEN.read_text(encoding="utf-8")
    data = json.loads(result.stdout)
    assert data["sweep"] is None
    assert "duration_ms" not in data


def test_table_output(snapshot: Path) -> None:
    result = run(*base(snapshot))
    assert result.exit_code == 0, result.output
    out = result.stdout
    golden = json.loads(GOLDEN.read_text(encoding="utf-8"))
    total = golden["estimate"]["totals"]["total_usd"]
    assert out.startswith("Scenario: baseline\n")
    assert f"Total: {float(total):.2f} USD per month" in out
    assert "Coverage:" in out
    assert "Bottlenecks (9 of 9, the first to be full on top):" in out
    header = next(line for line in out.splitlines() if line.lstrip().startswith("RANK"))
    assert header.split() == ["RANK", "RESOURCE", "DIMENSION", "PEAK", "USE", "SATURATION", "SCALE"]
    first = next(line for line in out.splitlines() if line.lstrip().startswith("1 "))
    assert first.split() == ["1", "aws_db_instance.main", "db_write_per_s", "1666.7%", "0.06x"]
    assert "Unserved demand: none" in out
    assert "Not assessable: 11 resource dimensions" in out
    assert "no benchmark for aws_lb on network_bps" in out
    assert "not assessable: not assessable" not in out
    assert "Prices: aws aws-20261201T000000Z-" in out
    assert "Sweep" not in out


def test_top_limits_the_bottleneck_rows(snapshot: Path) -> None:
    result = run(*base(snapshot, "--top", "2"))
    assert result.exit_code == 0, result.output
    assert "Bottlenecks (2 of 9, the first to be full on top):" in result.stdout


def test_scenario_file_toggles_and_unserved_demand(snapshot: Path, tmp_path: Path) -> None:
    scenario = tmp_path / "no-bucket.yaml"
    scenario.write_text(
        "name: no media bucket\n"
        "toggles: {aws_s3_bucket.media: false}\n"
        "load_inputs: {driver_values: {users: 2000}}\n"
    )
    result = run(*base(snapshot, "--scenario", str(scenario)))
    assert result.exit_code == 0, result.output
    out = result.stdout
    assert out.startswith("Scenario: no media bucket\n")
    assert "Unserved demand:" in out and "Unserved demand: none" not in out
    assert "object_put -> aws_s3_bucket.media" in out
    assert "(target excluded)" in out
    as_json = run(*base(snapshot, "--scenario", str(scenario), "--format", "json"))
    data = json.loads(as_json.stdout)
    states = data["estimate"]["resource_states"]
    assert states["aws_s3_bucket.media"] == ResourceState.EXCLUDED.value


def test_sweep(snapshot: Path) -> None:
    result = run(*base(snapshot, "--sweep"))
    assert result.exit_code == 0, result.output
    assert "Sweep:" in result.stdout
    assert "HIGHEST PEAK USE" in result.stdout
    as_json = run(*base(snapshot, "--sweep", "--format", "json"))
    assert len(json.loads(as_json.stdout)["sweep"]["points"]) == 20


def test_hand_usage_replaces_the_load_figure(snapshot: Path, tmp_path: Path) -> None:
    usage = tmp_path / "usage.yaml"
    usage.write_text("aws_s3_bucket.media:\n  put_requests_per_month: 1000\n")
    result = run(*base(snapshot, "--usage", str(usage), "--format", "json"))
    assert result.exit_code == 0, result.output
    items = json.loads(result.stdout)["estimate"]["line_items"]
    puts = [
        i for i in items if i["address"] == "aws_s3_bucket.media" and "put" in i["component_id"]
    ]
    assert puts and float(puts[0]["quantity"]) == pytest.approx(1000)


def test_adjustments_replace_the_scenario_pricing(snapshot: Path, tmp_path: Path) -> None:
    adjustments = tmp_path / "adj.yaml"
    adjustments.write_text("display: {code: EUR, usd_rate: 0.9, rate_date: 2026-12-01}\n")
    result = run(*base(snapshot, "--adjustments", str(adjustments)))
    assert result.exit_code == 0, result.output
    assert "In EUR:" in result.stdout


def test_out_file(snapshot: Path, tmp_path: Path) -> None:
    out = tmp_path / "evaluation.json"
    result = run(*base(snapshot, "--format", "json", "--out", str(out)))
    assert result.exit_code == 0, result.output
    assert f"wrote {out}: total " in result.stdout
    assert "top bottleneck aws_db_instance.main db_write_per_s" in result.stdout
    assert out.read_text(encoding="utf-8") == GOLDEN.read_text(encoding="utf-8")


def test_directory_stack_and_shipped_benchmarks(snapshot: Path) -> None:
    result = run(
        str(DATING_APP_STACK), "--prices", str(snapshot), "--definitions", str(DEFINITIONS)
    )
    assert result.exit_code == 0, result.output
    assert "Bottlenecks (" in result.stdout


def test_definition_warnings_go_to_stderr(snapshot: Path, tmp_path: Path) -> None:
    definitions = tmp_path / "defs.yaml"
    definitions.write_text(
        DEFINITIONS.read_text() + '  - op: db_read\n    to: "aws_db_instance.main"\n'
    )
    result = run(*base(snapshot)[:3], "--definitions", str(definitions))
    assert result.exit_code == 0, result.output
    assert "warning: definitions relations[9].op: no action causes db_read" in result.stderr


def test_definition_errors_exit_1(snapshot: Path, tmp_path: Path) -> None:
    definitions = tmp_path / "defs.yaml"
    definitions.write_text(
        "version: 1\ndrivers: {}\nactions: {}\nrelations:\n  - {op: nope, to: aws_lb.api}\n"
    )
    result = run(str(PARSED), "--prices", str(snapshot), "--definitions", str(definitions))
    assert result.exit_code == 1
    assert "error: definitions" in result.stderr
    assert "relations[0].op: unknown operation 'nope'" in result.stderr


@pytest.mark.parametrize(
    ("name", "text", "message"),
    [
        ("scenario", "overrides: {aws_instance.nowhere: {x: 1}}\n", "aws_instance.nowhere"),
        ("scenario", "- a\n", "a scenario file must be a mapping"),
        ("usage", "- a\n", "a usage file must map"),
        ("adjustments", "- a\n", "an adjustments file must be a mapping"),
    ],
)
def test_bad_input_files_exit_1(
    snapshot: Path, tmp_path: Path, name: str, text: str, message: str
) -> None:
    path = tmp_path / f"{name}.yaml"
    path.write_text(text)
    result = run(*base(snapshot, f"--{name}", str(path)))
    assert result.exit_code == 1, result.output
    assert message in result.stderr


def test_bad_benchmark_directory_exits_1(snapshot: Path, tmp_path: Path) -> None:
    (tmp_path / "broken.yaml").write_text("- id: x\n")
    result = run(*base(snapshot)[:5], "--benchmarks", str(tmp_path))
    assert result.exit_code == 1
    assert "error: benchmarks" in result.stderr


def test_definitions_are_required(snapshot: Path) -> None:
    result = run(str(PARSED), "--prices", str(snapshot))
    assert result.exit_code == 2


def test_unwritable_out_exits_1(snapshot: Path, tmp_path: Path) -> None:
    result = run(*base(snapshot, "--out", str(tmp_path / "missing" / "x.json")))
    assert result.exit_code == 1
    assert "cannot write" in result.stderr


def test_sweep_on_a_terminal_draws_progress_on_stderr(
    snapshot: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from stackweight.cli import progress_line

    monkeypatch.setattr(progress_line, "show_progress", lambda _stream, *, quiet: not quiet)
    monkeypatch.setattr(progress_line, "SHOW_AFTER_SECONDS", 0.0)
    result = run(*base(snapshot, "--sweep", "--format", "json"))
    assert result.exit_code == 0, result.output
    assert "Load sweep: point" in result.stderr
    # The line is cleared before anything else is said.
    after = result.stderr.rpartition("\r\x1b[2K")[2]
    assert all(line.startswith("warning: ") for line in after.splitlines())
    assert json.loads(result.stdout)["sweep"] is not None  # stdout stays clean JSON
    quiet = run(*base(snapshot, "--sweep", "--quiet"))
    assert quiet.exit_code == 0, quiet.output
    assert "Load sweep: point" not in quiet.stderr


def test_month_grows_stored_data(tmp_path: Path) -> None:
    prices = realistic_snapshot(tmp_path)
    args = [
        str(REALISTIC_TERRAFORM),
        "--prices",
        str(prices),
        "--definitions",
        str(REALISTIC_DEFINITIONS),
        "--benchmarks",
        str(BENCHMARKS),
        "--format",
        "json",
    ]

    def bucket_gb(*extra: str) -> float:
        result = run(*args, *extra)
        assert result.exit_code == 0, result.output
        items = json.loads(result.stdout)["estimate"]["line_items"]
        line = next(i for i in items if i["component_id"] == "standard_storage")
        return float(line["quantity"])

    # 900 GiB to start with, and about 557 GB of uploads and thumbnails each month. A month is
    # billed on its average: half of its own growth, and all of that of the months before.
    first, sixth = bucket_gb(), bucket_gb("--month", "6")
    assert first == pytest.approx(900 + 556.64 / 2, abs=0.01)
    assert sixth - 900 == pytest.approx(11 * (first - 900))
