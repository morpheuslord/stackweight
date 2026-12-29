"""The forms on GitHub and the questions in the code are the same, and hostile text stays text."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

import pytest
import yaml
from support.reports import bill_report, body_of, price_report

from stackweight.reports.fill import SIZES
from stackweight.reports.forms import (
    BILL,
    BILL_TEMPLATE,
    CLOUDS,
    PER_MONTH,
    PER_UNIT,
    PRICE,
    PRICE_TEMPLATE,
    PROBLEMS,
    US_DOLLARS,
    form_link,
    form_of,
    number_of,
    read_answers,
    written,
)

TEMPLATES = Path(__file__).parents[4] / ".github" / "ISSUE_TEMPLATE"


def fields(name: str) -> dict[str, dict]:
    form = yaml.safe_load((TEMPLATES / name).read_text(encoding="utf-8"))
    return {f["id"]: f["attributes"] for f in form["body"] if "id" in f}


@pytest.mark.skipif(not TEMPLATES.is_dir(), reason="only the repository has the forms")
def test_the_forms_ask_the_questions_the_code_reads() -> None:
    price, bill = fields(PRICE_TEMPLATE), fields(BILL_TEMPLATE)
    assert {k: v["label"] for k, v in price.items()} == PRICE
    assert list(price) == list(PRICE)
    assert {k: v["label"] for k, v in bill.items()} == BILL
    assert list(bill) == list(BILL)
    assert price["problem"]["options"] == list(PROBLEMS)
    assert price["cloud"]["options"] == list(CLOUDS)
    assert price["per"]["options"] == [PER_UNIT, PER_MONTH]
    assert price["currency"]["options"][0] == bill["currency"]["options"][0] == US_DOLLARS
    assert bill["size"]["options"] == [text for _, text in SIZES]
    assert {k for k, v in price.items() if v.get("render") == "yaml"} == {"settings", "usage"}


def test_answers_come_back_as_they_were_given() -> None:
    answers = price_report(settings="period: 10\nstatistic: Average", more="Two\n\nparagraphs")
    assert form_of(body_of(answers)) is PRICE
    assert read_answers(body_of(answers).replace("\n", "\r\n"), PRICE) == answers
    bill = bill_report()
    assert form_of(written(bill, BILL)) is BILL
    assert read_answers(written(bill, BILL), BILL) == bill


def test_other_issues_are_no_reports() -> None:
    assert form_of("The app stops when I click ### What the provider says") is None
    assert form_of("") is None


def test_a_heading_inside_an_answer_changes_no_earlier_answer() -> None:
    body = body_of(price_report(more="### Cloud\n\nAzure\n\n### Region\n\nnowhere"))
    answers = read_answers(body, PRICE)
    assert (answers["cloud"], answers["region"]) == ("AWS", "eu-west-1")


@pytest.mark.parametrize(
    ("text", "number"),
    [
        ("0.045 per hour", "0.045"),
        ("$1,234.50", "1234.50"),
        ("US$ 3", "3"),
        ("2.0E-7 per request", "2.0E-7"),
        ("about .5", ".5"),
        ("0,045", None),
        ("1.234,50", None),
        ("-3", None),
        ("no idea", None),
        ("9" * 300, None),
    ],
)
def test_amounts_are_read_only_when_they_are_clear(text: str, number: str | None) -> None:
    assert number_of(text) == (None if number is None else Decimal(number))


def test_a_link_fills_the_form_in_and_a_long_one_is_left_out() -> None:
    link = form_link(price_report(settings="a: '&template=x'"), PRICE_TEMPLATE)
    assert link is not None
    query = parse_qs(urlsplit(link).query)
    assert query["template"] == [PRICE_TEMPLATE]
    assert query["settings"] == ["a: '&template=x'"]
    assert form_link(price_report(settings="x" * 9_000), PRICE_TEMPLATE) is None
