"""``stackweight prices``: fetch, import and verify snapshot files. No network is used."""

import json
from pathlib import Path

import httpx
import pytest
import respx
from typer.testing import CliRunner

from stackweight.cli import prices_cmd
from stackweight.cli.app import app
from stackweight.pricing.snapshot_file import read_snapshot

FIXTURES = Path(__file__).parents[1] / "fixtures" / "pricing"
RECORDED = FIXTURES / "recorded"
ROWS = FIXTURES / "snapshots" / "aws_dating_app.rows.jsonl"
AWS = "https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonEC2"


def run(*args: str, env: dict[str, str] | None = None):
    return CliRunner().invoke(app, ["prices", *args], env=env)


def snapshot_rows(path: Path) -> list:
    header, rows = read_snapshot(path)
    return [header, list(rows)]


@respx.mock
def test_fetch_aws_writes_a_snapshot(tmp_path: Path) -> None:
    respx.get(f"{AWS}/current/region_index.json").mock(
        return_value=httpx.Response(200, content=(RECORDED / "aws/region_index.json").read_bytes())
    )
    respx.get(f"{AWS}/20261201000000/us-east-1/index.csv").mock(
        return_value=httpx.Response(
            200, content=(RECORDED / "aws/AmazonEC2-us-east-1.csv").read_bytes()
        )
    )
    out = tmp_path / "aws.jsonl.gz"
    result = run(
        "fetch", "aws", "--service", "AmazonEC2", "--region", "us-east-1", "--out", str(out)
    )
    assert result.exit_code == 0, result.output
    header, rows = snapshot_rows(out)
    assert header.provider == "aws"
    assert header.source == "aws-bulk-api"
    assert header.row_count == len(rows) == 7
    assert f"wrote {out}: 7 aws price rows" in result.output


@respx.mock
def test_fetch_failure_exits_1_and_writes_nothing(tmp_path: Path) -> None:
    respx.get(f"{AWS}/current/region_index.json").mock(return_value=httpx.Response(404))
    out = tmp_path / "aws.jsonl.gz"
    result = run("fetch", "aws", "--service", "AmazonEC2", "--out", str(out))
    assert result.exit_code == 1
    assert "answered HTTP 404" in result.output
    assert not out.exists()
    assert list(tmp_path.iterdir()) == []


@respx.mock
def test_a_misspelt_region_is_no_success(tmp_path: Path) -> None:
    """The prices outside any region are there whatever was asked for."""
    s3 = "https://pricing.us-east-1.amazonaws.com/offers/v1.0/aws/AmazonS3"
    index = {
        "regions": {
            "aws-other": {"currentVersionUrl": "/offers/v1.0/aws/AmazonS3/1/aws-other/index.json"}
        }
    }
    respx.get(f"{s3}/current/region_index.json").mock(return_value=httpx.Response(200, json=index))
    respx.get(f"{s3}/1/aws-other/index.csv").mock(
        return_value=httpx.Response(
            200, content=(RECORDED / "aws/AmazonEC2-us-east-1.csv").read_bytes()
        )
    )
    out = tmp_path / "aws.jsonl.gz"
    given = ("fetch", "aws", "--service", "AmazonS3", "--out", str(out), "--region")
    result = run(*given, "eu-wst-1")
    assert result.exit_code == 1
    assert "aws has no prices in a region called eu-wst-1; did you mean eu-west-1?" in result.output
    assert list(tmp_path.iterdir()) == []
    result = run(*given, "eu-west-1")
    assert result.exit_code == 0
    assert "these services have no prices of their own in eu-west-1" in result.output


@respx.mock
def test_fetch_with_no_rows_exits_1(tmp_path: Path) -> None:
    respx.get(f"{AWS}/current/region_index.json").mock(
        return_value=httpx.Response(200, content=(RECORDED / "aws/region_index.json").read_bytes())
    )
    out = tmp_path / "aws.jsonl.gz"
    result = run(
        "fetch", "aws", "--service", "AmazonEC2", "--region", "mars-north-1", "--out", str(out)
    )
    assert result.exit_code == 1
    assert "no prices found" in result.output
    assert not out.exists()


def test_fetch_gcp_needs_the_key_in_the_environment(tmp_path: Path) -> None:
    result = run(
        "fetch",
        "gcp",
        "--service",
        "Compute Engine",
        "--out",
        str(tmp_path / "g.jsonl.gz"),
        env={"GCP_PRICING_API_KEY": ""},
    )
    assert result.exit_code == 1
    assert "GCP_PRICING_API_KEY" in result.output


def test_fetch_builds_each_provider(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GCP_PRICING_API_KEY", "k")
    with httpx.Client() as client:
        assert prices_cmd.make_fetcher("aws", client).provider == "aws"
        assert prices_cmd.make_fetcher("azure", client).provider == "azure"
        assert prices_cmd.make_fetcher("gcp", client).provider == "gcp"


def test_fetch_rejects_unknown_provider(tmp_path: Path) -> None:
    result = run("fetch", "oracle", "--service", "x", "--out", str(tmp_path / "o.jsonl.gz"))
    assert result.exit_code == 2


def test_fetch_needs_a_service(tmp_path: Path) -> None:
    result = run("fetch", "aws", "--out", str(tmp_path / "a.jsonl.gz"))
    assert result.exit_code == 2


def test_import_rows_file(tmp_path: Path) -> None:
    out = tmp_path / "fixture.jsonl.gz"
    result = run("import", str(ROWS), "--out", str(out), "--source", "fixture: made-up")
    assert result.exit_code == 0, result.output
    header, rows = snapshot_rows(out)
    assert header.provider == "aws"
    assert header.source == "fixture: made-up"
    assert len(rows) == len(ROWS.read_text().splitlines())
    assert all(r.sku.startswith("FIXTURE-") for r in rows)


def test_import_default_source_names_the_file(tmp_path: Path) -> None:
    out = tmp_path / "s.jsonl.gz"
    assert run("import", str(ROWS), "--out", str(out)).exit_code == 0
    header, _ = snapshot_rows(out)
    assert header.source == "imported from aws_dating_app.rows.jsonl"


@pytest.mark.parametrize(
    ("lines", "message"),
    [
        (["{not json"], "line 1 is not a valid price row"),
        ([], "holds no price rows"),
        (["", "   "], "holds no price rows"),
    ],
)
def test_import_bad_rows(tmp_path: Path, lines: list[str], message: str) -> None:
    rows = tmp_path / "rows.jsonl"
    rows.write_text("\n".join(lines))
    result = run("import", str(rows), "--out", str(tmp_path / "s.jsonl.gz"))
    assert result.exit_code == 1
    assert message in result.output
    assert not (tmp_path / "s.jsonl.gz").exists()


def test_import_rejects_mixed_providers(tmp_path: Path) -> None:
    first = json.loads(ROWS.read_text().splitlines()[0])
    other = {**first, "provider": "gcp"}
    rows = tmp_path / "rows.jsonl"
    rows.write_text(json.dumps(first) + "\n" + json.dumps(other) + "\n")
    result = run("import", str(rows), "--out", str(tmp_path / "s.jsonl.gz"))
    assert result.exit_code == 1
    assert "line 2 is for gcp" in result.output


def test_import_rejects_overlong_line(tmp_path: Path) -> None:
    rows = tmp_path / "rows.jsonl"
    rows.write_text("x" * (2 << 20))
    result = run("import", str(rows), "--out", str(tmp_path / "s.jsonl.gz"))
    assert result.exit_code == 1
    assert "longer than" in result.output


def test_verify_good_and_bad(tmp_path: Path) -> None:
    good = tmp_path / "good.jsonl.gz"
    assert run("import", str(ROWS), "--out", str(good)).exit_code == 0
    result = run("verify", str(good))
    assert result.exit_code == 0, result.output
    assert "provider aws" in result.output
    assert "24 rows" in result.output
    assert "regions: eu-west-1" in result.output
    assert "AmazonEC2" in result.output
    bad = tmp_path / "bad.jsonl.gz"
    bad.write_bytes(b"nope")
    result = run("verify", str(good), str(bad))
    assert result.exit_code == 1
    assert "bad.jsonl.gz does not start with a valid snapshot header" in result.output


def test_unwritable_output_exits_1(tmp_path: Path) -> None:
    out = tmp_path / "missing" / "s.jsonl.gz"
    result = run("import", str(ROWS), "--out", str(out))
    assert result.exit_code == 1
    assert "cannot write" in result.output
