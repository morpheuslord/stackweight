"""Damaged files beside the code: exit code 1 and a message that names the file."""

from __future__ import annotations

import gzip
import re
from pathlib import Path

import pytest
from click.testing import Result
from support.fixture_snapshot import DATING_APP_STACK, FIXTURES, dating_app_snapshot
from typer.testing import CliRunner

from stackweight.cli.app import app

LOAD = FIXTURES / "definitions" / "dating_app.yaml"
MARK = b"\xef\xbb\xbf"


@pytest.fixture(scope="module")
def prices(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return dating_app_snapshot(tmp_path_factory.mktemp("prices"))


def run(command: str, *args: str | Path) -> Result:
    return CliRunner().invoke(app, [command, str(DATING_APP_STACK), *map(str, args)])


def refused(result: Result) -> str:
    """Return the message of a command that ended as documented."""
    assert isinstance(result.exception, SystemExit), result.exception
    assert result.exit_code == 1, result.output
    return result.stderr


@pytest.mark.parametrize(
    ("option", "content", "said"),
    [
        ("--usage", b"aws_lb.api: 5", "aws_lb.api: must map usage keys"),
        ("--usage", b"aws_lb.api: {bytes_per_month: 1" + b"0" * 400 + b"}", "is too large"),
        (
            "--usage",
            b"aws_lb.api: {bytes_per_month: '9" + b"9" * 400 + b" GiB'}",
            "a finite",
        ),
        ("--usage", "aws_lb.api: {}".encode("utf-16"), "it is not UTF-8 text"),
        ("--adjustments", b"month_hours: many", "month_hours: "),
        ("--adjustments", b"discount_pct: {awz: 10}", "discount_pct: awz is not one of aws, "),
        ("--adjustments", b"credits_usd: {amazon: 10}", "credits_usd: amazon is not one of"),
        ("--adjustments", b"a: [", "not valid YAML or JSON"),
    ],
)
def test_the_message_names_the_file(
    prices: Path, tmp_path: Path, option: str, content: bytes, said: str
) -> None:
    given = tmp_path / "given.yaml"
    given.write_bytes(content)
    message = refused(run("estimate", "--prices", prices, option, given))
    assert str(given) in message
    assert said in message


@pytest.mark.parametrize(
    ("option", "content", "said"),
    [
        ("--scenario", b"nme: x", "nme: Extra inputs are not permitted"),
        ("--csv", b"2026-12-01T00:00:00Z,1\nsoon,2\n", "line 2: 'soon' is not a time"),
        ("--csv", b'1,2\n"' + b"x" * 140_000, "it is not a CSV file"),
    ],
)
def test_files_of_an_evaluation(
    prices: Path, tmp_path: Path, option: str, content: bytes, said: str
) -> None:
    given = tmp_path / "given"
    given.write_bytes(content)
    message = refused(run("evaluate", "--prices", prices, "--definitions", LOAD, option, given))
    assert f"{given}: " in message
    assert said in message


def test_files_that_notepad_and_excel_saved_are_read(prices: Path, tmp_path: Path) -> None:
    """They begin with a byte order mark."""
    (tmp_path / "day.csv").write_bytes(MARK + b"2026-12-01T00:00:00Z,1\n2026-12-01T01:00:00Z,2\n")
    (tmp_path / "load.yaml").write_bytes(MARK + LOAD.read_bytes())
    load = ("--definitions", tmp_path / "load.yaml", "--csv", tmp_path / "day.csv")
    result = run("evaluate", "--prices", prices, *load)
    assert result.exit_code == 0, result.output


@pytest.mark.parametrize(
    ("content", "said"),
    [
        (b"- id: x\n  match: {provider: [aws]}\n", "mine.yaml[0]"),
        ("- id: \u00e9".encode("latin-1"), "mine.yaml: it is not UTF-8 text"),
        (None, "no .yaml file with figures in it"),
    ],
)
def test_benchmarks(prices: Path, tmp_path: Path, content: bytes | None, said: str) -> None:
    if content is not None:
        (tmp_path / "mine.yaml").write_bytes(content)
    given = ("--definitions", LOAD, "--benchmarks", tmp_path)
    assert said in refused(run("evaluate", "--prices", prices, *given))


def test_a_figure_with_zeros_too_many(prices: Path, tmp_path: Path) -> None:
    text = LOAD.read_text(encoding="utf-8")
    broken = tmp_path / "load.yaml"
    broken.write_text(re.sub(r"bytes_stored: [^,}\s]+", "bytes_stored: 1.0e+308", text))
    message = refused(run("evaluate", "--prices", prices, "--definitions", broken))
    assert "is too large to count with" in message


def test_a_catalog_without_a_cost_model(prices: Path, tmp_path: Path) -> None:
    message = refused(run("estimate", "--prices", prices, "--catalog", tmp_path))
    assert "holds no cost model" in message


def test_a_price_file_with_a_flipped_byte(prices: Path, tmp_path: Path) -> None:
    raw = prices.read_bytes()
    broken = tmp_path / "broken.jsonl.gz"
    for place in range(12, len(raw), len(raw) // 40):
        broken.write_bytes(raw[:place] + bytes([raw[place] ^ 0x40]) + raw[place + 1 :])
        assert broken.name in refused(run("estimate", "--prices", broken))
    broken.write_bytes(gzip.compress(gzip.decompress(raw) + b"x" * 2_000_000))
    assert broken.name in refused(run("estimate", "--prices", broken))


def test_a_rate_without_end_is_refused() -> None:
    result = run("load", "--definitions", LOAD, "--follow", "send_message", "--times", "inf")
    assert result.exit_code == 2
