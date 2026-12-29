"""A report about a real stack says nothing about whose stack it is."""

from __future__ import annotations

from pathlib import Path

import pytest
from support.made_up import made_up
from typer.testing import CliRunner

from stackweight.cli.app import app
from stackweight.reports.forms import BILL, PRICE, read_answers

PASSWORD = made_up()
TOKEN = made_up(name="token")
ROWS = (
    Path(__file__).parents[1] / "fixtures" / "pricing" / "snapshots" / "photo_shop_aws.rows.jsonl"
)
STACK = """
provider "aws" {
  region = "ap-south-1"
}

resource "aws_db_instance" "acme_customers" {
  identifier        = "acme-customers-prod"
  engine            = "postgres"
  instance_class    = "db.m6i.large"
  allocated_storage = 100
  storage_type      = "gp3"
  multi_az          = true
  username          = "acme_admin"
  password          = "PASSWORD"
  kms_key_id        = "arn:aws:kms:ap-south-1:123456789012:key/acme"
  tags = { Owner = "jane@acme.example", Team = "acme" }
}

resource "aws_instance" "acme_web" {
  ami           = "ami-0abc12345678"
  instance_type = "m6i.large"
  user_data     = "export TOKEN=VALUE # acme"
}
""".replace("PASSWORD", PASSWORD).replace("VALUE", TOKEN)


@pytest.fixture
def stack(tmp_path: Path) -> tuple[str, str]:
    (tmp_path / "code").mkdir()
    (tmp_path / "code" / "main.tf").write_text(STACK, encoding="utf-8")
    prices = tmp_path / "aws.jsonl.gz"
    run = CliRunner().invoke(app, ["prices", "import", str(ROWS), "--out", str(prices)])
    assert run.exit_code == 0, run.output
    return str(tmp_path / "code"), str(prices)


def test_a_price_report_has_the_settings_and_nothing_private(stack: tuple[str, str]) -> None:
    code, prices = stack
    run = CliRunner().invoke(
        app,
        [
            "report",
            "price",
            code,
            "--prices",
            prices,
            "--charge",
            "storage",
            "--resource",
            "aws_db_instance.acme_customers",
        ],
    )
    assert run.exit_code == 0, run.output
    answers = read_answers(run.stdout.split("Read it before")[0], PRICE)
    assert answers["type"] == "aws_db_instance"
    assert (answers["cloud"], answers["region"]) == ("AWS", "ap-south-1")
    for line in ("allocated_storage: 100", "engine: postgres", "instance_class: db.m6i.large"):
        assert line in answers["settings"]
    assert answers["charge"] == "storage"
    assert answers["stackweight"].endswith("per GB-month")
    for private in ("acme", "123456789012", "jane", PASSWORD, TOKEN, "ami-0abc"):
        assert private not in run.stdout + run.stderr
    assert "Nothing has been sent" in run.stderr
    assert "these settings alone give the same figures as your stack" in run.stderr


def test_several_charges_are_named_to_choose_from(stack: tuple[str, str]) -> None:
    code, prices = stack
    run = CliRunner().invoke(
        app,
        ["report", "price", code, "--prices", prices, "--resource", "aws_instance.acme_web"],
    )
    assert run.exit_code == 0, run.output
    assert "name the wrong one with --charge (instance_hours, root_volume_storage)" in run.stderr


@pytest.mark.parametrize(
    ("options", "said"),
    [
        (["--resource", "aws_instance.nope"], "no resource called aws_instance.nope"),
        (["--resource", "aws_instance.acme_web", "--charge", "x"], "its charges are: instance"),
    ],
)
def test_a_wrong_name_is_answered(stack: tuple[str, str], options: list[str], said: str) -> None:
    code, prices = stack
    run = CliRunner().invoke(app, ["report", "price", code, "--prices", prices, *options])
    assert run.exit_code == 1
    assert said in run.stderr


def test_a_bill_comparison_lists_services_and_no_names(stack: tuple[str, str]) -> None:
    code, prices = stack
    run = CliRunner().invoke(app, ["report", "bill", code, "--prices", prices])
    assert run.exit_code == 0, run.output
    answers = read_answers(run.stdout.split("Read it before")[0], BILL)
    assert answers["size"] == "Up to 10 resources"
    assert answers["costs"].startswith("AmazonRDS, 398.30,")
    assert "acme" not in run.stdout + run.stderr
