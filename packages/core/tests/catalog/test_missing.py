"""What the page "What is missing" says about prices, and that the checked-in copy is current."""

from __future__ import annotations

from pathlib import Path

import pytest
from typer.testing import CliRunner

from stackweight.catalog import Catalog
from stackweight.catalog.missing import (
    CLOUDS,
    END,
    START,
    TypeList,
    missing_report,
    put_between_marks,
    type_list,
)
from stackweight.cli.app import app
from stackweight.errors import StackweightError

PAGE = Path(__file__).parents[4] / "docs" / "benchmarks" / "missing.md"
REF = "https://aws.amazon.com/vpc/pricing/"


@pytest.fixture
def small(write_catalog, cost_model) -> Path:
    asks = {"id": "data", "unit": "GB", "quantity": "usage.a_bytes", "usage_keys": ["a_bytes"]}
    priced = cost_model("aws_eip", filters_checked="2026-12-19")
    price = priced["components"][0]["price"]
    priced["components"] += [
        {**asks, "price": price},
        {
            **asks,
            "id": "worked",
            "quantity": "usage.b_bytes",
            "usage_keys": ["b_bytes"],
            "price": price,
        },
        {
            **asks,
            "id": "silent",
            "quantity": "usage.c_bytes",
            "usage_keys": ["c_bytes"],
            "skip_without_usage": True,
            "price": price,
        },
    ]
    priced["gaps"] = [{"id": "spot", "when": "attrs.spot", "reason": "spot | has no price"}]
    gap = {
        "provider": "aws",
        "references": [REF],
        "components": [],
        "gaps": [{"id": "price", "when": "true", "reason": "sold on a contract; add your fee"}],
    }
    return write_catalog(
        {
            "aws/costmodels/aws_eip.yaml": priced,
            "aws/costmodels/aws_a.yaml": {"type": "aws_a", **gap},
            "aws/costmodels/aws_b.yaml": {"type": "aws_b", **gap},
            "aws/free.yaml": {"references": [REF], "types": ["aws_vpc"]},
            "aws/usage_assumptions.yaml": [
                {
                    "types": ["aws_eip"],
                    "usage_key": "b_bytes",
                    "value": "1000.0",
                    "range": [0.5, 2],
                    "reason": "Assumed",
                    "reference": REF,
                }
            ],
        }
    )


def types(*names: str) -> TypeList:
    return TypeList(
        provider="hashicorp/aws", version="6.0.0", commit="abc", date="2026-12-01", types=[*names]
    )


def test_report_names_everything_without_a_price(small):
    lists = {"aws": types("aws_eip", "aws_a", "aws_b", "aws_vpc", "aws_new")}
    report = missing_report(Catalog.load_dir(small), lists)
    assert "| Resource types of the Terraform provider | 5 |" in report
    assert "| Not known: shown as not priced | 1 |" in report
    assert "| Known, but without a price | 2 |" in report
    assert "| No price for some settings | 1 |" in report
    assert "| Billed by use, figure worked out | 1 |" in report
    assert "| Billed by use, figure asked for | 1 |" in report
    assert "| Left out until you give a figure | 1 |" in report
    assert "| Price filters never compared with a real price row | 3 |" in report
    assert "    `aws_new`" in report
    assert "| `aws_a`, `aws_b` | Sold on a contract; add your fee |" in report
    assert "| `aws_eip` | Spot \\| has no price |" in report
    assert "| `aws_eip` | `data` | `a_bytes` |" in report
    assert "| `aws_eip` | `silent` | `c_bytes` |" in report
    assert "- `aws_eip`: `data`, `worked`, `silent`" in report


def test_report_has_no_empty_box(small):
    report = missing_report(Catalog.load_dir(small), {"aws": types("aws_eip")})
    assert "Types that are not known" not in report


@pytest.mark.parametrize("provider", CLOUDS)
def test_shipped_lists_hold_resource_types(provider):
    found = type_list(provider)
    prefix = {"aws": "aws_", "azure": "azurerm_", "gcp": "google_"}[provider]
    assert len(found.types) > 1000
    assert found.types == sorted(set(found.types))
    assert all(t.startswith(prefix) and not t.endswith("_iam") for t in found.types)


def test_only_the_part_between_the_marks_changes():
    page = f"# Title\n\n{START}\nold\n{END}\n\nBy hand.\n"
    assert put_between_marks(page, "new\n") == f"# Title\n\n{START}\n\nnew\n\n{END}\n\nBy hand.\n"
    with pytest.raises(StackweightError, match="has no place"):
        put_between_marks("# Title\n", "new\n")


def test_command_writes_a_page_and_keeps_what_is_around_it(tmp_path, small):
    run = CliRunner().invoke
    page = tmp_path / "missing.md"
    args = ["catalog", "missing", "--dir", str(small)]
    assert "### AWS" in run(app, args).output
    assert run(app, [*args, "--out", str(page)]).exit_code == 0
    assert page.read_text(encoding="utf-8").startswith("| | AWS |")
    page.write_text(f"Mine\n{START}\nStale words.\n{END}\n", encoding="utf-8")
    assert run(app, [*args, "--out", str(page)]).exit_code == 0
    assert "Mine" in (text := page.read_text(encoding="utf-8")) and "Stale" not in text
    page.write_text("no marks", encoding="utf-8")
    failed = run(app, [*args, "--out", str(page)])
    assert failed.exit_code == 1
    assert page.read_text(encoding="utf-8") == "no marks"


def test_checked_in_page_is_current():
    page = PAGE.read_text(encoding="utf-8")
    assert page == put_between_marks(page, missing_report(Catalog.load_builtin())), (
        "run: stackweight catalog missing --out docs/benchmarks/missing.md"
    )
