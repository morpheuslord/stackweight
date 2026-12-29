"""``stackweight compare``, and the live and copy totals of the other commands."""

from __future__ import annotations

import json
import shutil
from decimal import Decimal
from pathlib import Path

import pytest
from support.fixture_snapshot import PHOTO_SHOP, photo_shop_snapshots
from typer.testing import CliRunner, Result

from stackweight.cli.app import app
from stackweight.history.model import Change
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack

LOAD = PHOTO_SHOP / "load.yaml"


@pytest.fixture(scope="module")
def prices(tmp_path_factory: pytest.TempPathFactory) -> list[str]:
    files = photo_shop_snapshots(tmp_path_factory.mktemp("prices"))
    return [text for path in files for text in ("--prices", str(path))]


@pytest.fixture(scope="module")
def after(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """The same system with a third API server."""
    root = tmp_path_factory.mktemp("after") / "shop"
    shutil.copytree(PHOTO_SHOP, root)
    main = root / "infra" / "main.tf"
    text = main.read_text(encoding="utf-8").replace("count         = 2", "count         = 3")
    main.write_text(text, encoding="utf-8")
    return root


def run(*args: str | Path) -> Result:
    return CliRunner().invoke(app, [str(a) for a in args])


def test_the_table_shows_the_causes_and_the_load(prices: list[str], after: Path) -> None:
    done = run("compare", PHOTO_SHOP, after, "--load", LOAD, "--copy", "staging", *prices)
    assert done.exit_code == 0, done.output
    out = done.stdout
    assert "a month more (" in out.splitlines()[0]
    assert "api-3 added [base]" in out
    assert "together" in out
    assert "Would break first: api, CPU" in out
    assert "api-3 added: helps. api, CPU" in out


def test_json_adds_up(prices: list[str], after: Path) -> None:
    done = run("compare", PHOTO_SHOP, after, "--load", LOAD, "--format", "json", *prices)
    assert done.exit_code == 0, done.output
    change = Change.model_validate_json(done.stdout)
    total = sum((s.usd for s in change.steps if s.usd is not None), Decimal(0))
    assert total == change.delta_usd
    assert "staging counts as part of the live system" in done.stderr
    assert "--copy staging" in done.stderr


def test_a_saved_scan_and_another_load(prices: list[str], tmp_path: Path) -> None:
    saved = tmp_path / "scan.json"
    saved.write_text(parse_stack(PHOTO_SHOP, ParseOptions()).model_dump_json(), encoding="utf-8")
    more = tmp_path / "more.yaml"
    text = LOAD.read_text(encoding="utf-8").replace("value: 200000", "value: 400000")
    more.write_text(text, encoding="utf-8")
    done = run(
        *("compare", saved, PHOTO_SHOP, "--load", LOAD, "--load-after", more),
        *("--copy", "staging", "--format", "markdown", "--title", "Photo shop", *prices),
    )
    assert done.exit_code == 0, done.output
    assert done.stdout.startswith("### Photo shop: $")
    assert "users: 200,000 to 400,000" in done.stdout


def test_what_cannot_be_read_is_said(prices: list[str], tmp_path: Path) -> None:
    broken = tmp_path / "x.json"
    broken.write_text("{}", encoding="utf-8")
    done = run("compare", broken, PHOTO_SHOP, *prices)
    assert done.exit_code == 1
    assert "is not a stack directory" in done.stderr


@pytest.mark.parametrize("command", ["estimate", "evaluate", "load"])
def test_live_total_then_each_copy(command: str, prices: list[str]) -> None:
    given = [] if command == "estimate" else ["--definitions", LOAD]
    done = run(command, PHOTO_SHOP, "--copy", "staging", *given, *prices)
    assert done.exit_code == 0, done.output
    out = done.stdout
    assert "Deployments of the live system:" in out
    assert "  base (Terraform): " in out
    assert "Copy staging (Terraform): " in out
    assert "(not in the total)" in out
    assert "note:" not in done.stderr
    as_json = run(command, PHOTO_SHOP, "--copy", "staging", "--format", "json", *given, *prices)
    data = json.loads(as_json.stdout)
    (copy,) = data["copies"]
    assert (copy["name"], copy["copy_of"]) == ("staging", None)
    if command != "load":
        found = copy if command == "estimate" else copy["estimate"]
        assert f"{float(found['totals']['total_usd']):.2f} USD per month" in out


def test_a_deployment_kept_somewhere_else(prices: list[str], tmp_path: Path) -> None:
    for name in ("infra", "photos"):
        shutil.copytree(PHOTO_SHOP / name, tmp_path / name)
    done = run(
        *("estimate", tmp_path / "infra", "--with", f"thumbs={tmp_path / 'photos'}"),
        *("--with", PHOTO_SHOP / "staging", "--copy", "staging", *prices),
    )
    assert done.exit_code == 0, done.output
    assert "thumbs (Terraform)" in done.stdout
    assert "Copy staging" in done.stdout


@pytest.mark.parametrize(
    ("extra", "message"),
    [
        (["--copy", "nothing"], "no deployment has that name (there are: base, archive"),
        (["--with", "x=/nowhere"], "there is no /nowhere"),
    ],
)
def test_a_wrong_name_is_said(extra: list[str], message: str, prices: list[str]) -> None:
    done = run("estimate", PHOTO_SHOP, *extra, *prices)
    assert done.exit_code == 1
    assert message in " ".join(done.stderr.split())


def test_an_action_followed_through_the_system(prices: list[str]) -> None:
    given = [PHOTO_SHOP, "--copy", "staging", "--definitions", LOAD, *prices]
    done = run("load", *given, "--follow", "share_photo", "--times", "2")
    assert done.exit_code == 0, done.output
    lines = done.stdout.splitlines()
    assert lines[0].startswith("Share photo at 2 times today's rate: 27.8 a second at the peak")
    crossing = next(line for line in lines if "AWS ap-south-1 to Azure centralindia" in line)
    assert "4.1 ms" in crossing
    as_json = run("load", *given, "--follow", "share_photo", "--format", "json")
    assert json.loads(as_json.stdout)["flow"]["action"] == "share_photo"
    wrong = run("load", *given, "--follow", "nothing")
    assert wrong.exit_code == 1
    assert "there are: view_photo, share_photo, resize_photo" in " ".join(wrong.stderr.split())


def test_what_has_no_price_is_not_called_no_change(prices: list[str], tmp_path: Path) -> None:
    server = (
        'provider "aws" { region = "ap-south-1" }\n'
        'resource "aws_instance" "api" {\n  ami = "ami-1"\n  instance_type = "m6i.large"\n}\n'
    )
    stream = 'resource "aws_kinesis_stream" "events" {\n  name = "events"\n  shard_count = 2\n}\n'
    for name, code in (("before", server), ("after", server + stream)):
        (tmp_path / name).mkdir()
        (tmp_path / name / "main.tf").write_text(code, encoding="utf-8")
    result = run("compare", tmp_path / "before", tmp_path / "after", *prices)
    first, second, *rest = result.stdout.splitlines()
    assert first.startswith("cost not known: events has no known price ($")
    assert second == "events has no known price, so nobody can say what that costs."
    assert not any("no change" in line or "0.00  together" in line for line in rest)
    assert (
        "the aws price file has no prices of AmazonKinesis, so 2 charges are not in the total; "
        "add --service AmazonKinesis to stackweight prices fetch aws"
    ) in result.stderr
    found = json.loads(
        run("compare", tmp_path / "before", tmp_path / "after", *prices, "--format", "json").stdout
    )
    assert found["not_known"] == ["events"]
    assert found["missing_prices"] == [
        {
            "provider": "aws",
            "service": "AmazonKinesis",
            "charges": 1,
            "fetch": "stackweight prices fetch aws --service AmazonKinesis",
        }
    ]
    markdown = run(
        "compare", tmp_path / "before", tmp_path / "after", *prices, "--format", "markdown"
    )
    assert markdown.stdout.startswith("### Cost and load: cost not known: events")


def _servers(at: Path, sizes: dict[str, str]) -> Path:
    at.mkdir()
    blocks = [
        f'resource "aws_instance" "{name}" {{\n  ami = "ami-1"\n  instance_type = "{size}"\n}}\n'
        for name, size in sizes.items()
    ]
    head = 'provider "aws" { region = "ap-south-1" }\n'
    (at / "main.tf").write_text(head + "".join(blocks), encoding="utf-8")
    return at


SHARED_WORK = """\
version: 1
drivers:
  users: {kind: count, value: 200000}
  views: {kind: rate, value: 200, per: users, every: day}
actions:
  view:
    rate: "drivers.views * drivers.users"
    request:
      at: "aws_instance.*"
      reply: 10KB
      steps:
        - {do: compute, time: 4ms}
"""


@pytest.mark.parametrize(
    ("before", "after", "said"),
    [
        (
            ["web", "api"],
            ["web", "api", "job"],
            ["job added: helps. api and 2 like it, CPU, 46% to 31%"],
        ),
        (
            ["web", "api", "job"],
            ["web", "job"],
            ["api removed: makes it worse. job and 1 like it, CPU, 31% to 46%"],
        ),
        (
            ["web", "api"],
            ["web", "api", "job", "mail"],
            ["job and mail added: helps. api and 3 like it, CPU, 46% to 23%"],
        ),
    ],
    ids=["one more", "the first one gone", "two more at once"],
)
def test_servers_written_one_by_one_are_one_part(
    before: list[str], after: list[str], said: list[str], prices: list[str], tmp_path: Path
) -> None:
    size = "m6i.large"
    a = _servers(tmp_path / "a", dict.fromkeys(before, size))
    b = _servers(tmp_path / "b", dict.fromkeys(after, size))
    load = tmp_path / "load.yaml"
    load.write_text(SHARED_WORK, encoding="utf-8")
    given = ("compare", a, b, *prices, "--load", load)
    lines = [line.strip() for line in run(*given).stdout.splitlines()]
    assert [line for line in lines if "helps" in line or "makes it worse" in line] == said
    scene = json.loads(run(*given, "--format", "json").stdout)["scenes"][0]
    shown = [*scene["before"]["limits"], *scene["after"]["limits"]]
    shown += [x for fix in scene["fixes"] for x in (*fix["before"], *fix["after"])]
    known = {f"aws_instance.{name}" for name in (*before, *after)}
    assert {x["address"] for x in shown} <= known
    assert {m for x in shown for m in x["members"]} == known


def test_the_same_change_to_every_server_is_one_line(prices: list[str], tmp_path: Path) -> None:
    names = ["a", "b", "c", "d"]
    small = _servers(tmp_path / "small", dict.fromkeys(names, "m6i.large"))
    big = _servers(tmp_path / "big", dict.fromkeys(names, "m6i.xlarge"))
    load = tmp_path / "load.yaml"
    load.write_text(SHARED_WORK, encoding="utf-8")
    result = run("compare", small, big, *prices, "--load", load)
    lines = [line for line in result.stdout.splitlines() if "instance_type:" in line]
    assert len(lines) == 1
    assert "a server and 3 like it" in lines[0]
    assert result.stdout.count("helps") + result.stdout.count("makes it worse") <= 1


def test_an_option_that_one_version_uses_is_not_called_unused(
    prices: list[str], tmp_path: Path
) -> None:
    code = '{}resource "aws_instance" "api" {{\n  ami = "ami-1"\n  instance_type = {}\n}}\n'
    open_, fixed = tmp_path / "open", tmp_path / "fixed"
    for at, head, size in (
        (open_, 'provider "aws" {}\nvariable "size" {}\n', "var.size"),
        (fixed, 'provider "aws" { region = "ap-south-1" }\n', '"m6i.large"'),
    ):
        at.mkdir()
        (at / "main.tf").write_text(code.format(head, size), encoding="utf-8")
    given = ("--region", "ap-south-1", "--var", "size=m6i.large", "--var", "sise=1")
    result = run("compare", open_, fixed, *prices, *given)
    assert "changes nothing" not in result.stderr
    assert "a value for size" not in result.stderr
    assert result.stderr.count("a value for sise") == 1
    assert "$0" not in result.stdout.splitlines()[0]
    again = run("compare", fixed, fixed, *prices, "--region", "ap-south-1")
    assert again.stderr.count("--region ap-south-1 changes nothing") == 1
