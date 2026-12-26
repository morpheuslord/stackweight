"""What the code leaves open is said the same way to every command, and a slip is named."""

from __future__ import annotations

import json
import re
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from click.testing import Result
from support.kubernetes import SHOP, snapshot
from typer.testing import CliRunner

from stackweight.cli.app import app

CLUSTER = "service=eks,region=ap-south-1,node_type=m7i.large,nodes=2"
OPEN = 'provider "aws" {}\nresource "aws_instance" "a" { instance_type = "m7i.large" }\n'
LOAD = """
version: 1
drivers: {users: {kind: count, value: 1000}}
actions:
  hit: {rate: drivers.users / 100, ops: {cpu_ms: 5}}
relations: []
"""


def run(*args: object) -> Result:
    return CliRunner().invoke(app, [str(a) for a in args])


def document(*args: object) -> dict[str, Any]:
    done = run(*args, "--format", "json")
    assert done.exit_code == 0, done.output
    found: dict[str, Any] = json.loads(done.stdout)
    return found


def said(done: Result) -> str:
    plain = re.sub(r"\x1b\[[0-9;]*m", "", done.stderr)
    return " ".join(plain.split())


@pytest.fixture(scope="module")
def prices(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return snapshot(tmp_path_factory.mktemp("prices"))


@pytest.fixture
def machine(tmp_path: Path) -> Path:
    (tmp_path / "machine").mkdir()
    (tmp_path / "machine/main.tf").write_text(OPEN)
    (tmp_path / "load.yaml").write_text(LOAD)
    return tmp_path / "machine"


def _total(found: dict[str, Any]) -> Decimal:
    return Decimal(found["totals"]["total_usd"])


def test_every_command_takes_the_region_the_code_leaves_open(machine: Path, prices: Path) -> None:
    here = ("--prices", prices, "--region", "ap-south-1")
    load = ("--definitions", machine.parent / "load.yaml")
    lost = document("estimate", machine, "--prices", prices)
    assert lost["coverage"]["counts"]["unpriced"] == 1
    want = _total(document("estimate", machine, *here))
    assert want > 0
    evaluated = document("evaluate", machine, *here, *load)
    assert _total(evaluated["estimate"]) == want
    assert document("load", machine, *here, *load)["limits"] == evaluated["load"]["limits"]
    change = document("compare", machine, machine, *here)
    assert Decimal(change["before"]["total_usd"]) == want
    out = machine.parent / "stack.json"
    assert run("parse", machine, "--region", "aws=ap-south-1", "--out", out).exit_code == 0
    assert _total(document("estimate", out, "--prices", prices)) == want


def test_a_region_is_for_one_cloud_and_never_replaces_the_code(
    machine: Path, prices: Path, tmp_path: Path
) -> None:
    both = tmp_path / "both"
    both.mkdir()
    (both / "main.tf").write_text(OPEN + 'resource "google_compute_network" "n" { name = "n" }\n')
    done = run("estimate", both, "--prices", prices, "--region", "ap-south-1")
    assert done.exit_code == 1
    assert "say of which cloud: aws=..., gcp=..." in said(done)
    done = run("estimate", machine, "--prices", prices, "--region", "oracle=x")
    assert done.exit_code == 1
    assert "oracle is not one of aws, azure and gcp" in said(done)
    (machine / "main.tf").write_text(OPEN.replace("{}", '{ region = "ap-south-1" }', 1))
    done = run("estimate", machine, "--prices", prices, "--region", "us-east-1")
    assert "changes nothing: the code says every region" in said(done)
    assert "us-east-1" not in done.stdout


def test_load_and_compare_take_a_cluster(prices: Path, tmp_path: Path) -> None:
    shop = SHOP / "manifests"
    args = ("--prices", prices, "--cluster", CLUSTER)
    want = _total(document("estimate", shop, *args))
    assert want > 0
    load = tmp_path / "load.yaml"
    pods = "kubernetes.kubernetes_deployment.shop/web"
    load.write_text(LOAD.replace("relations: []", f"relations: [{{op: cpu_ms, to: {pods}}}]"))
    evaluated = document("evaluate", shop, *args, "--definitions", load)
    assert _total(evaluated["estimate"]) == want
    held = document("load", shop, *args, "--definitions", load)["limits"]
    assert held == evaluated["load"]["limits"]
    assert {limit["address"] for limit in held} == {pods}
    assert Decimal(document("compare", shop, shop, *args)["after"]["total_usd"]) == want


def test_compare_takes_deployments_kept_elsewhere(machine: Path, prices: Path) -> None:
    here = ("--prices", prices, "--region", "ap-south-1")
    one = _total(document("estimate", machine, *here))
    other = machine.parent / "other"
    other.mkdir()
    (other / "main.tf").write_text(OPEN.replace('"a"', '"b"'))
    added = document("compare", machine, machine, *here, "--with-after", f"other={other}")
    assert Decimal(added["before"]["total_usd"]) == one
    assert Decimal(added["after"]["total_usd"]) == 2 * one
    later = machine.parent / "later"
    later.mkdir()
    (later / "main.tf").write_text(OPEN)
    both = ("--with", f"other={other}", "--with-after", f"other={later}")
    changed = document("compare", machine, machine, *here, *both)
    assert Decimal(changed["before"]["total_usd"]) == 2 * one
    assert Decimal(changed["after"]["total_usd"]) == 2 * one
    out = machine.parent / "stack.json"
    assert run("parse", machine, "--with", f"other={other}", "--out", out).exit_code == 0
    assert len(json.loads(out.read_text())["deployments"]) == 2
    done = run("parse", machine, "--with", "other=nowhere", "--out", out)
    assert done.exit_code == 1
    assert "there is no nowhere" in said(done)


def test_what_nothing_takes_is_named(machine: Path, prices: Path) -> None:
    (machine / "main.tf").write_text('variable "size" { default = "m7i.large" }\n' + OPEN)
    usage = machine.parent / "usage.yaml"
    usage.write_text("aws_instance.a: {cpu_credit_vcpu_hours_per_mont: 5}\n")
    done = run(
        *("estimate", machine, "--prices", prices, "--usage", usage, "--region", "ap-south-1"),
        *("--var", "sizee=t3.micro", "--var", "size=m7i.large", "--var-file", "none.tfvars"),
        *("--cluster", f"overlays/prod:{CLUSTER}"),
    )
    assert done.exit_code == 0, done.output
    text = said(done)
    assert "nothing in the code takes a value for sizee" in text
    assert "value for size," not in text
    assert "variable file none.tfvars was not found" in text
    assert "no folder overlays/prod holds Kubernetes objects" in text
    assert "did you mean cpu_credit_vcpu_hours_per_month?" in text


def test_a_figure_of_the_load_that_nothing_reads_is_named(machine: Path, prices: Path) -> None:
    load = machine.parent / "load.yaml"
    load.write_text(LOAD + "usage:\n  - {target: aws_instance.a, figures: {credits: 4}}\n")
    args = ("--prices", prices, "--region", "ap-south-1", "--definitions", load)
    found = document("evaluate", machine, *args)["load"]["diagnostics"]
    assert "usage[0].figures.credits" in {d["path"] for d in found if d["level"] == "warning"}
