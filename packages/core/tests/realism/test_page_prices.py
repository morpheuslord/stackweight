"""Single prices as the providers' pricing pages print them, and the command that checks them.

``cases/gcp_pages.yaml`` holds figures copied from Google Cloud's pages;
``prices/gcp_pages.jsonl`` the rows of its price list that the filters of these cases match.
"""

from __future__ import annotations

from pathlib import Path

import pytest
from support.realism import REALISM, catalog, price_rows
from typer.testing import CliRunner

from stackweight.cli.app import app
from stackweight.estimate.page_check import Case, check_case, read_cases
from stackweight.pricing.fetchers.base import PriceRow
from stackweight.pricing.snapshot_file import write_snapshot
from stackweight.pricing.snapshot_source import SnapshotPriceSource

CASES = REALISM / "cases" / "gcp_pages.yaml"


def _rows() -> list[PriceRow]:
    return [row.model_copy(update={"provider": "gcp"}) for row in price_rows("gcp_pages")]


@pytest.fixture(scope="module")
def price_file(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("prices") / "gcp.jsonl.gz"
    write_snapshot(_rows(), path, provider="gcp", source="extract")
    return path


@pytest.fixture(scope="module")
def prices(price_file: Path) -> SnapshotPriceSource:
    return SnapshotPriceSource.load([price_file])


@pytest.mark.parametrize("case", read_cases(CASES), ids=lambda case: case.id)
def test_the_price_picked_is_the_one_on_the_page(case: Case, prices: SnapshotPriceSource) -> None:
    done = check_case(case, catalog(), prices)
    assert done.state == "same", (done.why, done.figures)


def test_the_command_lists_what_differs_and_what_has_no_price(
    price_file: Path, tmp_path: Path
) -> None:
    run = CliRunner().invoke(app, ["prices", "check", str(CASES), "--prices", str(price_file)])
    assert run.exit_code == 0, run.output
    assert run.output.strip().endswith("same")
    moved = tmp_path / "moved.yaml"
    text = CASES.read_text(encoding="utf-8")
    case = text[text.index("- id: page-build") : text.index("- id: page-logging")]
    moved.write_text(case.replace("usd: '0.006'", "usd: '0.007'"), encoding="utf-8")
    run = CliRunner().invoke(app, ["prices", "check", str(moved), "--prices", str(price_file)])
    assert run.exit_code == 1
    assert "page-build: differs (https://cloud.google.com/build/pricing" in run.output
    assert "build_minutes: page 0.007, estimate 0.006" in run.output
    moved.write_text(case.replace("us-central1", "europe-west9"), encoding="utf-8")
    some = [row for row in _rows() if row.service != "Cloud Build"]
    less = tmp_path / "less.jsonl.gz"
    write_snapshot(some, less, provider="gcp", source="extract")
    run = CliRunner().invoke(app, ["prices", "check", str(moved), "--prices", str(less)])
    assert run.exit_code == 1
    assert "1 cases: 1 no price" in run.output


def test_a_file_that_holds_no_cases_is_named(price_file: Path, tmp_path: Path) -> None:
    wrong = tmp_path / "wrong.yaml"
    wrong.write_text("- id: x\n", encoding="utf-8")
    run = CliRunner().invoke(app, ["prices", "check", str(wrong), "--prices", str(price_file)])
    assert run.exit_code == 1
    assert "wrong.yaml is not a file of price checks" in run.output


def test_the_azure_figures_can_be_read() -> None:
    """They are compared with the whole price list every week, which is too large to keep here."""
    assert len(read_cases(REALISM / "cases" / "azure_pages.yaml")) >= 10
