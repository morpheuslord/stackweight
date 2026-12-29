"""Every corrected price stays right, and the checks of a correction file hold."""

from __future__ import annotations

from pathlib import Path

import pytest
from support.reports import alarm_rows, reader
from typer.testing import CliRunner

from stackweight.catalog import Catalog
from stackweight.cli.app import app
from stackweight.reports.case import CaseError
from stackweight.reports.correction import (
    check_correction,
    check_official,
    is_own_page,
    read_correction,
    write_correction,
)

CORRECTIONS = Path(__file__).parents[1] / "corrections"
FILE = """\
kind: match
source: https://aws.amazon.com/cloudwatch/pricing/
read: 2026-12-29
says: A high resolution alarm costs 0.30 dollars a month.
region: eu-west-1
stack:
  aws_cloudwatch_metric_alarm.this: {period: 10}
charge: high_resolution_alarm
before: 0.10
after: 0.30
prices:
  - service: AmazonCloudWatch
    sku: HIGH
    region: eu-west-1
    unit: Alarms
    usd_per_unit: 0.30
    term: on_demand
    attributes: {usagetype: "EU-CW:HighResAlarmMonitorUsage", productFamily: Alarm}
"""


@pytest.fixture(scope="module")
def catalog() -> Catalog:
    return Catalog.load_builtin()


def test_every_corrected_price_is_right(catalog: Catalog) -> None:
    for path in sorted(CORRECTIONS.glob("*.yaml")):
        correction = read_correction(path.read_text(encoding="utf-8"))
        assert not check_correction(correction, catalog), path.name


def test_a_right_correction_passes_and_reads_back_the_same(catalog: Catalog) -> None:
    correction = read_correction(FILE)
    assert check_correction(correction, catalog) == []
    assert read_correction(write_correction(correction)) == correction


def test_a_catalog_that_is_still_wrong_fails(catalog: Catalog) -> None:
    wrong = read_correction(FILE.replace("after: 0.30", "after: 0.50"))
    assert "gives $0.3 a month, not $0.5" in check_correction(wrong, catalog)[0]


def test_the_version_without_the_fix_has_to_give_the_wrong_amount(catalog: Catalog) -> None:
    found = check_correction(read_correction(FILE), catalog, uncorrected=True)
    assert "the version without the fix gives $0.3 a month, not $0.1" in found[0]


def test_a_correction_that_corrects_nothing_fails(catalog: Catalog) -> None:
    same = read_correction(FILE.replace("before: 0.10", "before: 0.30"))
    assert check_correction(same, catalog) == [
        "before and after are the same amount, so nothing is corrected"
    ]


def test_made_up_rows_are_found_in_the_official_list(catalog: Catalog) -> None:
    correction = read_correction(FILE)
    assert check_official(correction, catalog, reader(alarm_rows())) == []
    other = read_correction(FILE.replace("usd_per_unit: 0.30", "usd_per_unit: 0.31"))
    assert "HIGH costs 0.3 in the official list, not 0.31" in " ".join(
        check_official(other, catalog, reader(alarm_rows()))
    )
    gone = read_correction(FILE.replace("sku: HIGH", "sku: INVENTED"))
    assert "INVENTED is not in the official list" in " ".join(
        check_official(gone, catalog, reader(alarm_rows()))
    )


@pytest.mark.parametrize(
    ("old", "new", "said"),
    [
        ("https://aws.amazon.com/cloudwatch/pricing/", "https://example.com/aws", "a page of AWS"),
        ("kind: match", "kind: other", "kind"),
        ("says: A high", "extra: 1\nsays: A high", "extra"),
        ("dollars a month.", "dollars in account 123456789012.", "an account number"),
        ("aws_cloudwatch_metric_alarm.this", "nobody_knows.this", "not a resource type"),
        ("kind: match", "kind: !!python/object/apply:os.system [id]", "cannot be read"),
        ("before: 0.10", "before: [", "cannot be read"),
    ],
)
def test_a_bad_file_says_what_is_wrong(old: str, new: str, said: str) -> None:
    with pytest.raises(CaseError, match=said):
        read_correction(FILE.replace(old, new))


@pytest.mark.parametrize(
    ("address", "own"),
    [
        ("https://aws.amazon.com/vpc/pricing/", True),
        ("https://docs.aws.amazon.com/x", True),
        ("https://aws.amazon.com.example.com/x", False),
        ("https://aws.amazon.com@example.com/x", False),
        ("https://aws.amazon.com:8443/x", False),
        ("https://notaws.amazon.com/x", False),
        ("http://aws.amazon.com/x", False),
        ("javascript:alert(1)", False),
        ("https://aws.amazon.com/x) [y](https://example.com", False),
        ("", False),
    ],
)
def test_only_pages_of_the_provider_count(address: str, own: bool) -> None:
    assert is_own_page("aws", address) is own


def test_the_command_checks_only_what_changed(tmp_path: Path) -> None:
    old, new = tmp_path / "old", tmp_path / "new"
    old.mkdir()
    new.mkdir()
    for folder in (old, new):
        (folder / "same.yaml").write_text("not even a correction", encoding="utf-8")
    (new / "alarm.yaml").write_text(FILE, encoding="utf-8")
    run = CliRunner().invoke(app, ["report", "fix", str(new), "--changed-since", str(old)])
    assert (run.exit_code, run.output) == (0, "alarm.yaml: as the file says\n")
    run = CliRunner().invoke(app, ["report", "fix", str(new)])
    assert run.exit_code == 1
    assert "same.yaml: not as the file says" in run.output
