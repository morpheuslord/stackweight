"""``stackweight estimate``: a stack and price snapshots in, an estimate out."""

import json
import zipfile
from pathlib import Path

import pytest
from support.fixture_snapshot import (
    DATING_APP_STACK,
    DATING_APP_USAGE,
    dating_app_snapshot,
)
from typer.testing import CliRunner

from stackweight.cli.app import app
from stackweight.cli.estimate_table import render_table
from stackweight.estimate.model import Estimate, ResourceState

PARSED = DATING_APP_STACK / "expected.parsed.json"
GOLDEN = DATING_APP_STACK / "expected.estimate.json"


def run(*args: str):
    return CliRunner().invoke(app, ["estimate", *args])


@pytest.fixture(scope="module")
def snapshot(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return dating_app_snapshot(tmp_path_factory.mktemp("prices"))


def test_json_output_matches_the_golden_estimate(snapshot: Path) -> None:
    result = run(
        str(PARSED),
        "--prices",
        str(snapshot),
        "--usage",
        str(DATING_APP_USAGE),
        "--format",
        "json",
    )
    assert result.exit_code == 0, result.output
    assert result.stdout == GOLDEN.read_text(encoding="utf-8")


def test_directory_stack_is_parsed_first(snapshot: Path) -> None:
    result = run(str(DATING_APP_STACK), "--prices", str(snapshot), "--format", "json")
    assert result.exit_code == 0, result.output
    estimate = Estimate.model_validate_json(result.stdout)
    assert estimate.resource_states["aws_nat_gateway.a"] is ResourceState.PRICED
    assert estimate.totals.total_usd > 0


def test_zip_stack(snapshot: Path, tmp_path: Path) -> None:
    archive = tmp_path / "stack.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        for path in sorted(DATING_APP_STACK.rglob("*.tf*")):
            zf.write(path, path.relative_to(DATING_APP_STACK).as_posix())
    result = run(str(archive), "--prices", str(snapshot), "--format", "json")
    assert result.exit_code == 0, result.output
    assert "aws_nat_gateway.a" in Estimate.model_validate_json(result.stdout).resource_states


def test_table_output(snapshot: Path) -> None:
    result = run(str(PARSED), "--prices", str(snapshot), "--usage", str(DATING_APP_USAGE))
    assert result.exit_code == 0, result.output
    golden = Estimate.model_validate_json(GOLDEN.read_text(encoding="utf-8"))
    out = result.stdout
    assert out.splitlines()[0].split() == [
        "RESOURCE",
        "COMPONENT",
        "CATEGORY",
        "QUANTITY",
        "MONTHLY",
        "USD",
    ]
    assert "aws_nat_gateway.a" in out
    assert "AWS free allowance: CloudFront 1 TB data out" in out
    assert "35.04" in out  # 730 hours at the fixture's 0.048
    assert f"Total: {golden.totals.total_usd:.2f} USD per month" in out
    assert "Range:" in out
    assert "Coverage:" in out
    assert "Not priced:" in out
    assert "of which worked out: $" in out
    assert "Worked out, as nobody gave the figure:" in out
    assert "Prices: aws aws-20261201T000000Z-" in out


def test_out_file(snapshot: Path, tmp_path: Path) -> None:
    out = tmp_path / "estimate.json"
    result = run(str(PARSED), "--prices", str(snapshot), "--format", "json", "--out", str(out))
    assert result.exit_code == 0, result.output
    assert f"wrote {out}: total " in result.stdout
    Estimate.model_validate_json(out.read_text())


def test_adjustments_file(snapshot: Path, tmp_path: Path) -> None:
    adjustments = tmp_path / "adj.yaml"
    adjustments.write_text(
        "discount_pct: {aws: 10}\ndisplay: {code: EUR, usd_rate: 0.9, rate_date: 2026-12-01}\n"
    )
    result = run(
        str(PARSED),
        "--prices",
        str(snapshot),
        "--usage",
        str(DATING_APP_USAGE),
        "--adjustments",
        str(adjustments),
    )
    assert result.exit_code == 0, result.output
    assert "adjustment:discount" in result.stdout
    assert "In EUR:" in result.stdout
    assert "converted at 0.9 on 2026-12-01" in result.stdout


def test_warnings_for_unused_usage_and_missing_provider(snapshot: Path, tmp_path: Path) -> None:
    usage = tmp_path / "usage.yaml"
    usage.write_text("aws_s3_bucket.nowhere:\n  stored_bytes: 1\n")
    stack = json.loads(PARSED.read_text())
    stack["resources"].append(
        {
            **stack["resources"][0],
            "address": "google_storage_bucket.b",
            "type": "google_storage_bucket",
            "provider": "gcp",
            "name": "b",
        }
    )
    edited = tmp_path / "stack.json"
    edited.write_text(json.dumps(stack))
    result = run(str(edited), "--prices", str(snapshot), "--usage", str(usage))
    assert result.exit_code == 0, result.output
    assert "warning: no price snapshot for gcp" in result.stderr
    assert "warning: usage for aws_s3_bucket.nowhere matches no resource" in result.stderr


def test_parse_options_ignored_for_parsed_stack(snapshot: Path) -> None:
    result = run(str(PARSED), "--prices", str(snapshot), "--var", "x=1")
    assert result.exit_code == 0
    assert (
        "warning: --env, --var-file, --var, --workspace, --extra-var and --cluster" in result.stderr
    )


@pytest.mark.parametrize(
    ("name", "content", "message"),
    [
        ("usage.yaml", "x: 3\n", "x: must map usage keys"),
        ("adj.yaml", "surprise: 1\n", "surprise"),
    ],
)
def test_bad_input_files_exit_1(
    snapshot: Path, tmp_path: Path, name: str, content: str, message: str
) -> None:
    path = tmp_path / name
    path.write_text(content)
    flag = "--usage" if name.startswith("usage") else "--adjustments"
    result = run(str(PARSED), "--prices", str(snapshot), flag, str(path))
    assert result.exit_code == 1
    assert message in result.stderr


def test_corrupt_snapshot_exits_1(tmp_path: Path) -> None:
    bad = tmp_path / "bad.jsonl.gz"
    bad.write_bytes(b"x")
    result = run(str(PARSED), "--prices", str(bad))
    assert result.exit_code == 1
    assert "does not start with a valid snapshot header" in result.stderr


def test_two_snapshots_for_one_provider_exit_1(snapshot: Path) -> None:
    result = run(str(PARSED), "--prices", str(snapshot), "--prices", str(snapshot))
    assert result.exit_code == 1
    assert "two price snapshots for aws" in result.stderr


def test_file_that_is_not_a_stack_exits_1(snapshot: Path, tmp_path: Path) -> None:
    junk = tmp_path / "junk.json"
    junk.write_text('{"hello": 1}')
    result = run(str(junk), "--prices", str(snapshot))
    assert result.exit_code == 1
    assert "is not a stack directory, a zip archive or a ParsedStack JSON file" in result.stderr


def test_empty_directory_exits_1(snapshot: Path, tmp_path: Path) -> None:
    result = run(str(tmp_path), "--prices", str(snapshot))
    assert result.exit_code == 1


def test_bad_catalog_exits_1(snapshot: Path, tmp_path: Path) -> None:
    catalog = tmp_path / "catalog"
    (catalog / "aws").mkdir(parents=True)
    (catalog / "aws" / "free.yaml").write_text("types: [\n")
    result = run(str(PARSED), "--prices", str(snapshot), "--catalog", str(catalog))
    assert result.exit_code == 1


def test_unwritable_out_exits_1(snapshot: Path, tmp_path: Path) -> None:
    out = tmp_path / "missing" / "e.json"
    result = run(str(PARSED), "--prices", str(snapshot), "--out", str(out))
    assert result.exit_code == 1
    assert "cannot write" in result.stderr


@pytest.mark.parametrize(
    "args",
    [
        [str(PARSED)],
        [str(PARSED), "--prices", "missing.jsonl.gz"],
        [str(PARSED), "--prices", str(PARSED), "--format", "yaml"],
        ["no-such-stack", "--prices", str(PARSED)],
    ],
)
def test_usage_errors_exit_2(args: list[str]) -> None:
    assert run(*args).exit_code == 2


def test_usage_file_that_is_not_utf8_exits_1(snapshot: Path, tmp_path: Path) -> None:
    usage = tmp_path / "usage.yaml"
    usage.write_bytes(b"\xff\xfe\x00")
    result = run(str(PARSED), "--prices", str(snapshot), "--usage", str(usage))
    assert result.exit_code == 1
    assert f"cannot read {usage}" in result.stderr


def test_catalog_problems_are_listed_and_counted(snapshot: Path, tmp_path: Path) -> None:
    catalog = tmp_path / "catalog"
    (catalog / "aws").mkdir(parents=True)
    for n in range(7):
        (catalog / "aws" / f"stray{n}.txt").write_text("x")
    result = run(str(PARSED), "--prices", str(snapshot), "--catalog", str(catalog))
    assert result.exit_code == 1
    assert "has problems: " in result.stderr
    assert "(and 2 more)" in result.stderr


def test_table_without_range_or_snapshots() -> None:
    golden = Estimate.model_validate_json(GOLDEN.read_text(encoding="utf-8"))
    bare = golden.model_copy(update={"range_usd": None, "snapshot_ids": {}})
    text = render_table(bare)
    assert "Range:" not in text
    assert "Prices:" not in text
    assert text.endswith("\n")
