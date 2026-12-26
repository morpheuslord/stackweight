"""The same question gets the same number from every command, and nothing is left out quietly."""

from __future__ import annotations

import json
import shutil
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from click.testing import Result
from support.fixture_snapshot import CREATED_AT, PHOTO_SHOP, SOURCE, photo_shop_snapshots
from typer.testing import CliRunner

from stackweight.cli.app import app
from stackweight.pricing.snapshot_file import read_snapshot, write_snapshot

LOAD = PHOTO_SHOP / "load.yaml"
COPY = ("--copy", "staging")


def run(*args: object) -> Result:
    return CliRunner().invoke(app, [str(a) for a in args])


def shown(*args: object) -> str:
    done = run(*args)
    assert done.exit_code == 0, done.output
    return done.stdout


def document_of(*args: object) -> dict[str, Any]:
    found: dict[str, Any] = json.loads(shown(*args))
    return found


def document(*args: object) -> dict[str, Any]:
    return document_of(*args, "--format", "json")


def given(files: list[Path]) -> list[str]:
    return [text for path in files for text in ("--prices", str(path))]


@pytest.fixture(scope="module")
def files(tmp_path_factory: pytest.TempPathFactory) -> list[Path]:
    return photo_shop_snapshots(tmp_path_factory.mktemp("prices"))


@pytest.fixture(scope="module")
def no_transfer(files: list[Path], tmp_path_factory: pytest.TempPathFactory) -> list[Path]:
    """The same prices as somebody has who did not fetch those of data transfer."""
    aws, azure = files
    out = tmp_path_factory.mktemp("less") / "aws.jsonl.gz"
    _, rows = read_snapshot(aws)
    kept = (row for row in rows if row.service != "AWSDataTransfer")
    write_snapshot(kept, out, provider="aws", source=SOURCE, created_at=CREATED_AT)
    return [out, azure]


def test_a_service_without_prices_is_named_with_how_to_get_it(no_transfer: list[Path]) -> None:
    done = run("evaluate", PHOTO_SHOP, *given(no_transfer), "--definitions", LOAD, *COPY)
    assert done.exit_code == 0, done.output
    assert "the aws price file has no prices of AWSDataTransfer" in done.stderr
    assert "add --service AWSDataTransfer to stackweight prices fetch aws" in done.stderr
    assert "aws.internet_egress" in done.stdout


def test_what_is_left_out_of_a_total_lowers_its_coverage(
    files: list[Path], no_transfer: list[Path]
) -> None:
    args = ("--definitions", LOAD, *COPY)
    full = document("evaluate", PHOTO_SHOP, *given(files), *args)["estimate"]
    less = document("evaluate", PHOTO_SHOP, *given(no_transfer), *args)["estimate"]
    assert less["coverage"]["counts"] == full["coverage"]["counts"]
    missing = [i for i in less["line_items"] if not i["priced"]]
    states = less["resource_states"]
    partly = [i for i in missing if states[i["address"]] != "unpriced"]
    assert less["coverage"]["charges_without_price"] == len(partly)
    assert less["coverage"]["partly_priced"] == len({i["address"] for i in partly})
    assert less["coverage"]["score"] < full["coverage"]["score"] < 1


def test_more_instances_do_not_send_more_data(files: list[Path], tmp_path: Path) -> None:
    load = tmp_path / "load.yaml"
    load.write_text(LOAD.read_text().replace("value: 200000", "value: 500000"))
    found = document(
        *("load", PHOTO_SHOP, *given(files), "--definitions", load, *COPY),
        *("--profile", "spike:to=5,rise=2m,hold=40m"),
    )
    (fix,) = found["timeline"]["survival"]["steps"]
    assert fix["value"] == 6
    evaluated = document("evaluate", PHOTO_SHOP, *given(files), "--definitions", load, *COPY)
    alone = [
        Decimal(item["monthly_usd"])
        for item in evaluated["estimate"]["line_items"]
        if item["address"] == "infra:aws_instance.api[0]"
        and item["monthly_usd"] is not None
        and item["flow"] is None
    ]
    assert Decimal(fix["usd_per_month"]) == pytest.approx(sum(alone) * 4, abs=Decimal("0.02"))


def test_a_size_without_a_price_is_no_saving(files: list[Path], tmp_path: Path) -> None:
    after = tmp_path / "after"
    shutil.copytree(PHOTO_SHOP, after)
    main = after / "infra" / "main.tf"
    main.write_text(main.read_text().replace('"m6i.large"', '"m9z.large"'))
    args = ("compare", PHOTO_SHOP, after, *given(files), "--load", LOAD, *COPY)
    found = document(*args)
    assert found["lost_price"] == ["api-1", "api-2"]
    (step,) = [s for s in found["steps"] if s["lost_price"]]
    assert step["title"] == "api-1 and api-2 changed size"
    assert "saving" not in found["summary"]
    assert found["scenes"][0]["after"]["holds_users"] is None
    text = shown(*args)
    assert text.startswith("cost not known: 2 resources have no price any more")
    assert "How many users it holds is not known now" in text
    gate = run(*args, "--fail-if", "cost>+10%")
    assert gate.exit_code == 5
    assert "the cost is not known" in gate.stderr
    back = document("compare", after, PHOTO_SHOP, *args[3:])
    assert back["lost_price"] == []
    assert "had no known price" in back["steps"][0]["why"]


TWO_ON_ONE_FUNCTION = """\
version: 1
drivers:
  users: {kind: count, value: 200000}
  photos: {kind: rate, value: 2, per: users, every: day}
actions:
  archive_photo:
    rate: "drivers.photos * drivers.users"
    runs_on: aws_lambda_function.resize
    request:
      steps:
        - {do: object_put, to: azurerm_storage_account.photos, send: 2MB}
  tag_photo:
    rate: "drivers.photos * drivers.users"
    runs_on: aws_lambda_function.resize
    request:
      steps:
        - {do: object_get, to: aws_s3_bucket.media, receive: 2MB}
        - {do: compute, time: 600ms}
"""


def test_each_action_pays_for_what_it_does(files: list[Path], tmp_path: Path) -> None:
    load = tmp_path / "load.yaml"
    load.write_text(TWO_ON_ONE_FUNCTION)
    args = (*given(files), "--definitions", load, *COPY)
    lines = document("evaluate", PHOTO_SHOP, *args)["estimate"]["line_items"]
    mine = [i for i in lines if i["address"].endswith("resize") and i["priced"]]
    (egress,) = [Decimal(i["monthly_usd"]) for i in mine if i["flow"] is not None]
    assert egress > 1000
    sends = document("load", PHOTO_SHOP, *args, "--follow", "archive_photo")
    other = document("load", PHOTO_SHOP, *args, "--follow", "tag_photo")
    (crossing,) = [h for h in sends["flow"]["hops"] if h["kind"] == "crossing"]
    assert Decimal(crossing["usd"]) == pytest.approx(egress, abs=Decimal("0.01"))
    # The one that sends nothing works 600 of the 650 ms, and pays for them.
    (works,) = [h for h in other["flow"]["hops"] if h["address"].endswith("resize")]
    time = sum(Decimal(i["monthly_usd"]) for i in mine if i["flow"] is None)
    assert time * Decimal("0.8") < Decimal(works["usd"]) < time


WORK_ON_THE_DATABASE = """\
version: 1
drivers:
  users: {kind: count, value: 200000}
  views: {kind: rate, value: 20, per: users, every: day}
actions:
  view_page:
    rate: "drivers.views * drivers.users"
    request:
      at: "aws_instance.api[*]"
      steps:
        - {do: db_read, to: aws_db_instance.primary, receive: 2KB, wait: 3ms}
        - {do: compute, to: aws_db_instance.primary, time: 7ms}
"""


def test_work_on_another_machine_is_a_hop(files: list[Path], tmp_path: Path) -> None:
    load = tmp_path / "load.yaml"
    load.write_text(WORK_ON_THE_DATABASE)
    args = (*given(files), "--definitions", load, *COPY, "--follow", "view_page")
    flow = document("load", PHOTO_SHOP, *args)["flow"]
    works = [h for h in flow["hops"] if h["detail"] == "works 7 ms on it"]
    assert [(h["address"], h["adds_ms"]) for h in works] == [("infra:aws_db_instance.primary", 7)]
    assert flow["waited_ms"] == pytest.approx(sum(h["adds_ms"] or 0 for h in flow["hops"]))


def test_a_stack_that_was_never_built_is_an_error(files: list[Path], tmp_path: Path) -> None:
    (tmp_path / "cdk.json").write_text('{"app": "npx ts-node bin/app.ts"}')
    (tmp_path / "bin").mkdir()
    (tmp_path / "bin" / "app.ts").write_text('import * as cdk from "aws-cdk-lib";\n')
    for command in (
        ("estimate", tmp_path, *given(files)),
        ("evaluate", tmp_path, *given(files), "--definitions", LOAD),
        ("load", tmp_path, "--definitions", LOAD),
        ("compare", tmp_path, PHOTO_SHOP, *given(files)),
    ):
        done = run(*command)
        assert done.exit_code == 1, command[0]
        assert "error: no resources found. cdk.json: The CDK app has no cdk.out" in done.stderr


def test_what_a_template_leaves_out_is_named(files: list[Path], tmp_path: Path) -> None:
    (tmp_path / "main.yaml").write_text(
        "AWSTemplateFormatVersion: '2010-09-09'\nResources:\n"
        "  Queue: {Type: AWS::SQS::Queue}\n"
        "  Child: {Type: AWS::CloudFormation::Stack, Properties: {TemplateURL: ./gone.yaml}}\n"
    )
    done = run("estimate", tmp_path, *given(files))
    assert done.exit_code == 0, done.output
    assert "warning: main.yaml" in done.stderr
    assert "gone.yaml" in done.stderr


def _without_flows(estimate: dict[str, Any]) -> dict[tuple[str, str], Decimal]:
    """Return what is paid besides traffic between parts, and the free part of that traffic."""
    out: dict[tuple[str, str], Decimal] = {}
    for i in estimate["line_items"]:
        free_traffic = i["rule_id"] == "aws.free.internet_egress"
        if i["flow"] is None and i["monthly_usd"] is not None and not free_traffic:
            key = (i["address"], i["component_id"])
            out[key] = out.get(key, Decimal(0)) + Decimal(i["monthly_usd"])
    return out


def test_every_command_gives_the_same_total_and_the_same_limit(
    files: list[Path], tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("URL", "PROJECT", "KEY", "KEY_FILE"):
        monkeypatch.delenv(f"STACKWEIGHT_AGENT_{name}", raising=False)
    monkeypatch.setenv("GIT_AUTHOR_NAME", "ana")
    shop = tmp_path / "shop"
    shutil.copytree(PHOTO_SHOP, shop)
    shutil.rmtree(shop / "staging")
    evaluated = document("evaluate", shop, *given(files), "--definitions", LOAD)
    total = Decimal(evaluated["estimate"]["totals"]["total_usd"])
    limits = document("load", shop, *given(files), "--definitions", LOAD)["limits"]
    assert limits == evaluated["load"]["limits"]
    # A limit says how far the average may grow; the peak, three times as busy, gets there first.
    users, peak = 200_000, 3
    holds = min(x["holds_until"] for x in limits if x["holds_until"] is not None) * users / peak
    change = document("compare", shop, shop, *given(files), "--load", LOAD)
    (scene,) = change["scenes"]
    assert change["steps"] == []
    # A usage file can say all that the load says but what goes from one part to another.
    usage = tmp_path / "usage.json"
    usage.write_text(json.dumps(evaluated["load"]["usage"]))
    estimated = document("estimate", shop, *given(files), "--usage", usage)
    assert _without_flows(estimated) == _without_flows(evaluated["estimate"])
    (shop / ".stackweight").mkdir()
    (shop / "load.yaml").rename(shop / ".stackweight" / "load")
    scanned = document_of("scan", *given(files), "--json", "-C", shop)["after"]
    assert Decimal(change["after"]["total_usd"]) == total
    assert Decimal(scanned["total_usd"]) == total
    assert scene["after"]["holds_users"] == pytest.approx(holds)
    assert scanned["holds_users"] == pytest.approx(holds)
