"""``--env``: one name for every value file, on each command that reads code."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from click.testing import Result
from support.fixture_snapshot import dating_app_snapshot
from typer.testing import CliRunner

from stackweight.cli.app import app

CODE = """
provider "aws" { region = "eu-west-1" }
variable "size" { default = 1 }
variable "servers" { default = 1 }
resource "aws_launch_template" "web" { instance_type = "t3.medium" }
resource "aws_autoscaling_group" "web" {
  min_size         = 1
  max_size         = var.size
  desired_capacity = 1
  launch_template { id = aws_launch_template.web.id }
}
resource "aws_instance" "api" {
  count         = var.servers
  ami           = "ami-0"
  instance_type = "t3.medium"
}
"""
LOAD = """version: 1
drivers:
  users: {kind: count, value: 100000}
  pages: {kind: rate, value: 200, per: users, every: day}
actions:
  view:
    rate: drivers.users * drivers.pages
    request:
      at: aws_autoscaling_group.web
      steps:
        - {do: compute, time: 18ms}
runtime:
  - {target: aws_autoscaling_group.web, vcpus: 2, concurrency: 200}
"""


def run(*args: str) -> Result:
    result = CliRunner().invoke(app, list(args))
    assert result.exit_code == 0, result.output
    return result


@pytest.fixture(scope="module")
def prices(tmp_path_factory: pytest.TempPathFactory) -> str:
    return str(dating_app_snapshot(tmp_path_factory.mktemp("prices")))


@pytest.fixture
def code(tmp_path: Path) -> Path:
    root = tmp_path / "shop"
    root.mkdir()
    (root / "main.tf").write_text(CODE)
    (root / "prod.tfvars").write_text("size = 20\nservers = 3\n")
    (root / "staging.tfvars").write_text("servers = 2\n")
    return root


def total(result: Result) -> float:
    return float(json.loads(result.stdout)["totals"]["total_usd"])


def test_estimate_names_what_it_did_not_use(code: Path, prices: str) -> None:
    plain = run("estimate", str(code), "--prices", prices, "--format", "json")
    assert "note: prod.tfvars and staging.tfvars are not in use. Pick one with --env prod." in (
        plain.stderr
    )
    prod = run("estimate", str(code), "--prices", prices, "--format", "json", "--env", "production")
    assert "not in use" not in prod.stderr
    assert total(prod) > total(plain) > 0
    named = run(
        *("estimate", str(code), "--prices", prices, "--format", "json"),
        *("-f", str(code / "prod.tfvars")),
    )
    assert total(named) == total(prod)


def test_a_wrong_name_ends_the_command(code: Path, prices: str) -> None:
    result = CliRunner().invoke(
        app, ["estimate", str(code), "--prices", prices, "--env", "produktion"]
    )
    assert result.exit_code == 1
    assert "no environment called produktion (there are: prod, staging)" in result.stderr


def test_load_says_which_file_would_add_instances(code: Path, tmp_path: Path) -> None:
    load = tmp_path / "load.yaml"
    load.write_text(LOAD)
    told = run("load", str(code), "--definitions", str(load), "--profile", "spike:to=5").stdout
    assert (
        "Nothing adds instances. prod.tfvars, which is not in use, sets max_size of "
        "aws_autoscaling_group.web to 20 (it is 1 now)." in " ".join(told.split())
    )
    picked = run("load", str(code), "--definitions", str(load), "--env", "staging").stdout
    assert "prod.tfvars" not in picked


def test_two_environments_of_the_same_code(code: Path, prices: str) -> None:
    result = run(
        *("compare", str(code), "--env-a", "staging", "--env-b", "prod"),
        *("--prices", prices, "--format", "json"),
    )
    change = json.loads(result.stdout)
    assert float(change["after"]["total_usd"]) > float(change["before"]["total_usd"]) > 0
    alone = CliRunner().invoke(app, ["compare", str(code), "--prices", prices])
    assert alone.exit_code == 2


def test_an_earlier_version_may_not_have_it_yet(code: Path, prices: str, tmp_path: Path) -> None:
    old = tmp_path / "old"
    old.mkdir()
    (old / "main.tf").write_text(CODE)
    run("compare", str(old), str(code), "--env", "prod", "--prices", prices)
    result = CliRunner().invoke(
        app, ["compare", str(old), str(code), "--env", "qa", "--prices", prices]
    )
    assert result.exit_code == 1
    assert "neither version has an environment called qa" in result.stderr


def test_a_project_remembers_its_environment(
    code: Path, prices: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(code)
    first = run("scan", "--offline", "--prices", prices)
    assert "prod.tfvars and staging.tfvars are not in use" in " ".join(first.stdout.split())
    run("scan", "--offline", "--env", "prod")
    assert 'environment = "prod"' in (code / ".stackweight/project").read_text()
    again = json.loads(run("scan", "--offline", "--json").stdout)
    assert [d["environment"] for d in again["deployments"]] == ["prod"]
    assert [(e["name"], e["status"]) for e in again["environments"]] == [
        ("prod", "picked"),
        ("staging", "unused"),
    ]


def test_base_and_stage_can_differ(
    code: Path, prices: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    feed = code / "feed"
    feed.mkdir()
    (feed / "main.tf").write_text(CODE)
    (feed / "prod.tfvars").write_text("servers = 3\n")
    (feed / "qa.tfvars").write_text("servers = 2\n")
    monkeypatch.chdir(code)
    run("push", "--offline", "--prices", prices, "--env", "prod", "--env", "feed=qa", "-m", "One")
    found = json.loads(run("scan", "--offline", "--json").stdout)
    picked = {d["root"]: d["environment"] for d in found["deployments"]}
    assert picked == {".": "prod", "feed": "qa"}
    bad = CliRunner().invoke(app, ["scan", "--offline", "--env", "nowhere=qa"])
    assert bad.exit_code != 0
    assert "there is no deployment or folder nowhere" in " ".join(bad.output.split())
