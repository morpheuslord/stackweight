"""What a report of a wrong price is answered, with rows in place of the official list."""

from __future__ import annotations

import json
from collections.abc import Iterable
from pathlib import Path

import pytest
from support.reports import alarm_rows, bill_report, body_of, price_report, reader, row
from typer.testing import CliRunner

from stackweight.catalog import Catalog
from stackweight.cli import report_cmd
from stackweight.cli.app import app
from stackweight.pricing.errors import FetchError
from stackweight.pricing.fetchers.base import PriceRow
from stackweight.reports.bill import check_bill
from stackweight.reports.check import MARK, Answer, Verdict, check_price
from stackweight.reports.correction import read_correction
from stackweight.reports.forms import CHARGE_MISSING, NO_PRICE, PER_MONTH

SNAPSHOTS = Path(__file__).parents[1] / "fixtures" / "pricing" / "snapshots"
AZURE = SNAPSHOTS / "azure_stacks.rows.jsonl"


@pytest.fixture(scope="module")
def catalog() -> Catalog:
    return Catalog.load_builtin()


def check(catalog: Catalog, rows: Iterable[PriceRow] | None = None, **answers: str) -> Answer:
    listed = alarm_rows() if rows is None else rows
    return check_price(price_report(**answers), catalog, reader(listed))


def test_the_figure_comes_out_and_the_list_has_the_other_too(catalog: Catalog) -> None:
    answer = check(catalog)
    assert answer.verdict is Verdict.REPRODUCED
    assert answer.text.startswith(MARK)
    assert "Stackweight gives $0.10, as you saw, and your page says $0.30." in answer.text
    assert "The official list has both prices" in answer.text
    assert "`EU-CW:HighResAlarmMonitorUsage`" in answer.text
    assert answer.correction is not None
    file = read_correction(answer.correction)
    assert (str(file.before), str(file.after)) == ("0.1", "0.3")
    assert {r.sku for r in file.prices} == {"STANDARD", "HIGH"}


def test_only_the_service_that_the_case_needs_is_read(catalog: Catalog) -> None:
    asked: list[set[str]] = []
    check_price(price_report(), catalog, reader(alarm_rows(), asked))
    assert asked == [{"AmazonCloudWatch"}]


def test_a_setting_that_was_left_out_is_not_reproduced(catalog: Catalog) -> None:
    answer = check(catalog, settings="period: 10")
    assert answer.verdict is Verdict.NOT_REPRODUCED
    assert "gives $0.30: the same as your page" in answer.text
    answer = check(catalog, stackweight="0.20")
    assert answer.verdict is Verdict.NOT_REPRODUCED
    assert "a setting that changes the price may be missing" in answer.text


def test_no_price_where_the_list_has_one_is_confirmed(catalog: Catalog) -> None:
    rows = [row("NEW", "0.10", "EU-CW:RenamedAlarmUsage")]
    answer = check(catalog, rows, problem=NO_PRICE, stackweight="no price", provider="0.10")
    assert answer.verdict is Verdict.CONFIRMED
    assert "`EU-CW:RenamedAlarmUsage`" in answer.text
    assert answer.correction is not None
    assert "before: null" in answer.correction


def test_a_type_without_a_cost_model_is_confirmed(catalog: Catalog) -> None:
    answer = check(catalog, type="aws_made_up_thing", problem=NO_PRICE, stackweight="no price")
    assert answer.verdict is Verdict.CONFIRMED
    assert "needs a cost model" in answer.text


def test_a_missing_charge_is_settled_by_a_person(catalog: Catalog) -> None:
    answer = check(catalog, problem=CHARGE_MISSING, stackweight="no price", provider="0.77")
    assert answer.verdict is Verdict.REPRODUCED
    assert "Stackweight has no such charge. A person reads the page" in answer.text


def test_a_free_type_needs_a_person(catalog: Catalog) -> None:
    answer = check(catalog, type="aws_iam_role", problem=NO_PRICE, stackweight="no price")
    assert answer.verdict is Verdict.NEEDS_A_PERSON


def test_a_row_of_another_product_with_the_same_price_is_no_evidence(catalog: Catalog) -> None:
    other = [
        row("METRIC", "0.30", "EU-CW:MetricMonitorUsage", unit="Metrics"),
        row("STANDARD", "0.10", "EU-CW:AlarmMonitorUsage"),
    ]
    answer = check(catalog, other)
    assert answer.verdict is Verdict.REPRODUCED
    assert "METRIC" not in answer.text
    assert "The list alone can't settle" in answer.text


def test_an_azure_region_can_be_written_as_people_write_it(catalog: Catalog) -> None:
    def rows(_: str, services: set[str], regions: set[str] | None) -> list[PriceRow]:
        assert regions == {"westeurope"}
        return [
            PriceRow.model_validate(r)
            for r in map(json.loads, AZURE.read_text(encoding="utf-8").splitlines())
            if r["service"] in services
        ]

    answers = price_report(
        cloud="Azure",
        type="azurerm_nat_gateway",
        region="West Europe",
        stackweight="0.045",
        provider="0.09",
        charge="gateway_hours",
        page="https://azure.microsoft.com/en-us/pricing/details/azure-nat-gateway/",
    )
    answer = check_price(answers, catalog, rows)
    assert answer.verdict is Verdict.REPRODUCED, answer.text


def test_monthly_amounts_are_compared_as_a_whole(catalog: Catalog) -> None:
    answer = check(catalog, per=PER_MONTH, provider="0.55")
    assert answer.verdict is Verdict.REPRODUCED
    assert "A person reads the page" in answer.text


def test_a_price_per_million_is_the_same_as_one_per_request(catalog: Catalog) -> None:
    rows = [row("STANDARD", "0.0000001", "EU-CW:AlarmMonitorUsage")]
    answer = check(catalog, rows, stackweight="0.10 per million", provider="0.1000")
    assert answer.verdict is Verdict.NOT_REPRODUCED


@pytest.mark.parametrize(
    ("answers", "said"),
    [
        ({"page": "https://evil.example/aws.amazon.com"}, "a page of AWS itself"),
        ({"currency": "Another one"}, "US dollars"),
        ({"provider": "0,30"}, "needs an amount"),
        ({"stackweight": "cheap"}, "needs an amount"),
        ({"region": ""}, "Region"),
        ({"region": "../../etc"}, "region"),
        ({"type": "$(whoami)"}, "`$(whoami)` is not one"),
        ({"type": "azurerm_dashboard"}, "is not a type of AWS"),
        ({"settings": "!!python/object/apply:os.system ['id']"}, "cannot be read as YAML"),
        ({"settings": "[" * 500}, "cannot be read as YAML"),
        ({"settings": "x: " + "a" * 30_000}, "cannot be read as YAML"),
        ({"usage": "aws_lb.other: {a: 1}"}, "not in the settings"),
        ({"read": "yesterday"}, "needs a date"),
        ({"charge": "nothing_like_it"}, "There is no charge called `nothing_like_it`"),
    ],
)
def test_what_is_missing_is_named(catalog: Catalog, answers: dict[str, str], said: str) -> None:
    answer = check(catalog, **answers)
    assert answer.verdict is Verdict.NEEDS_MORE
    assert said in answer.text


def test_a_missing_figure_is_asked_for(catalog: Catalog) -> None:
    answer = check(catalog, (), type="aws_s3_bucket", problem=NO_PRICE, stackweight="no price")
    assert answer.verdict is Verdict.NEEDS_MORE
    assert "stored_bytes" in answer.text


def test_a_list_that_cannot_be_read_needs_a_person(catalog: Catalog) -> None:
    def broken(*_: object) -> list[PriceRow]:
        raise FetchError("the list answered HTTP 503")

    answer = check_price(price_report(), catalog, broken)
    assert answer.verdict is Verdict.NEEDS_A_PERSON
    assert "HTTP 503" in answer.text


def test_text_from_outside_comes_back_as_code_only(catalog: Catalog) -> None:
    nasty = "x` @everyone [a](https://evil.example) <img src=x>\u202e ### y"
    answer = check(catalog, type=nasty, charge=nasty, more=nasty)
    line = next(x for x in answer.text.splitlines() if "@everyone" in x)
    assert line.count("`") % 2 == 0
    assert "`x' @everyone [a](https://evil.example) <img src=x> ### y`" in line
    assert "\u202e" not in answer.text


def test_settings_cannot_end_the_code_block(catalog: Catalog) -> None:
    answer = check(catalog, settings="note: \"```\\n@everyone\"\nother: '````'")
    assert answer.verdict is Verdict.REPRODUCED
    opened = next(x for x in answer.text.splitlines() if x.endswith("yaml"))
    fence = opened.removesuffix("yaml")
    assert set(fence) == {"`"}
    assert answer.text.count(fence) == 2


def test_private_details_are_named_but_not_repeated(catalog: Catalog) -> None:
    answer = check(catalog, settings="topic: arn:aws:sns:eu-west-1:123456789012:ops")
    assert "seems to hold an account number, an ARN" in answer.text
    assert "123456789012" not in answer.text
    assert answer.correction is None
    fine = check(catalog, usage="stored_bytes: 536870912000")
    assert "seems to hold" not in fine.text


def test_the_command_writes_the_answer_and_its_label(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(report_cmd, "_official_rows", reader(alarm_rows()))
    report, out, fix = tmp_path / "r.md", tmp_path / "a.json", tmp_path / "f.yaml"
    report.write_text(body_of(price_report()), encoding="utf-8")
    run = CliRunner().invoke(
        app, ["report", "check", str(report), "--json", str(out), "--fix", str(fix)]
    )
    assert run.exit_code == 0, run.output
    data = json.loads(out.read_text(encoding="utf-8"))
    assert data["label"] == "price: reproduced"
    assert data["comment"] in run.stdout
    assert read_correction(fix.read_text(encoding="utf-8")).charge == "standard_alarm"
    report.write_text("Something else", encoding="utf-8")
    assert CliRunner().invoke(app, ["report", "check", str(report)]).exit_code == 3


def test_a_bill_is_read_and_the_largest_difference_comes_first() -> None:
    answer = check_bill(bill_report(load="requests a second | 240 | 200"))
    assert answer.verdict is Verdict.BILL
    lines = answer.text.splitlines()
    assert "| `AmazonEC2` | 412.50 | 431.10 | -4.3% |" in lines
    assert "| `AmazonRDS` | 198.00 | 197.62 | +0.2% |" in lines
    assert "| **Total** | 610.50 | 628.72 | -2.9% |" in lines
    assert "| `requests a second` | 240 | 200 | +20.0% |" in lines


def test_a_bill_says_what_is_missing_or_private() -> None:
    answer = check_bill(bill_report(costs="AmazonEC2, 12", month="November"))
    assert answer.verdict is Verdict.BILL_NEEDS_MORE
    assert "`AmazonEC2, 12` is not" in answer.text
    assert "needs a month such as" in answer.text
    answer = check_bill(bill_report(costs="Account 123456789012, 1, 2"))
    assert "an account number" in answer.text
