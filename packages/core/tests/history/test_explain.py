from __future__ import annotations

from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from support.estimating import resource
from support.history import (
    assert_adds_up,
    changed,
    renamed,
    shop,
    shop_evaluator,
    shop_load,
    version,
    without,
)

from stackweight.estimate.model import ResourceState
from stackweight.history.explain import explain, resource_history
from stackweight.history.model import Change, Step
from stackweight.history.version import Version
from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack

DB = "aws_db_instance.primary"
LOGS = "aws_cloudwatch_log_group.api"


def steps(change: Change, kind: str) -> list[Step]:
    return [s for s in change.steps if s.kind == kind]


def test_identical_versions_give_no_steps() -> None:
    change = explain(version(shop(), shop_load()), version(shop(), shop_load()))
    assert change.steps == []
    assert change.resources == []
    assert change.delta_usd == 0
    assert change.scenes[0].fixes == []
    assert change.summary == "Nothing differs between these two versions."


def test_several_new_resources_that_cost_nothing_are_a_difference() -> None:
    free = [resource(f"aws_iam_role.{name}", attrs={}) for name in ("one", "two")]
    more = shop().model_copy(update={"resources": [*shop().resources, *free]})
    change = explain(version(shop(), shop_load()), version(more, shop_load()))
    assert [r.status for r in change.resources] == ["added", "added"]
    assert change.delta_usd == 0
    assert change.summary.startswith("2 resources differ, at the same price.")


def test_the_totals_are_those_of_the_evaluator() -> None:
    after = without(shop(), "aws_instance.api[3]")
    change = explain(version(shop(), shop_load()), version(after, shop_load()))
    for side, stack in ((change.before, shop()), (change.after, after)):
        whole = shop_evaluator().evaluate(
            stack, version(stack).scenario, shop_load(), with_sweep=False
        )
        assert side.total_usd == whole.estimate.totals.total_usd
        assert side.coverage == whole.estimate.coverage.score


def test_an_edit_and_what_followed_from_it() -> None:
    """One API server less: its own cost goes, and the other three carry its traffic."""
    after = without(shop(), "aws_instance.api[3]")
    change = explain(version(shop(), shop_load()), version(after, shop_load()))
    assert_adds_up(change)
    (gone,) = steps(change, "remove")
    assert gone.title == "api-4 removed"
    assert gone.why == "m6i.large server in ap-south-1b"
    assert gone.usd is not None
    assert gone.usd < -70
    follows = steps(change, "follow")
    assert follows
    assert {s.caused_by for s in follows} == {gone.id}
    assert follows[0].title == "3 api servers send more through the gateway"
    assert follows[0].why == "NAT data processing: 444 to 591 GB a month"
    # 1 of 4 servers gone: each of the others does a third more, so a quarter fewer users fit.
    scene = change.scenes[0]
    assert scene.before.holds_users is not None
    assert scene.after.holds_users == pytest.approx(scene.before.holds_users * 0.75)
    (fix,) = scene.fixes
    assert fix.step == gone.id
    assert not fix.helps
    assert fix.label == "api"
    assert fix.after[0].used == pytest.approx(fix.before[0].used * 4 / 3)


def test_a_changed_setting_says_what_changed() -> None:
    after = changed(shop(), LOGS, retention_in_days=14)
    change = explain(version(shop(), shop_load()), version(after, shop_load()))
    assert_adds_up(change)
    (step, *rest) = change.steps
    assert step.kind == "change"
    assert step.title == "api logs kept for less time"
    assert step.why == "retention_in_days: 30 to 14"
    assert (step.file, step.line) == ("compute.tf", 33)
    assert [(a.name, a.before, a.after) for a in step.attributes] == [("retention_in_days", 30, 14)]
    assert all(s.caused_by == step.id for s in rest)
    (resource,) = [r for r in change.resources if r.address == LOGS]
    assert resource.status == "changed"
    assert resource.steps == [step.id]


def test_a_free_template_gets_the_blame_for_what_its_servers_cost(tmp_path: Path) -> None:
    def group(folder: str, size: str, more: str = "") -> Version:
        (tmp_path / folder).mkdir()
        (tmp_path / folder / "main.tf").write_text(
            f"""
            provider "aws" {{ region = "ap-south-1" }}
            resource "aws_launch_template" "web" {{
              image_id      = "ami-1"
              instance_type = "{size}"
            }}
            resource "aws_autoscaling_group" "web" {{
              min_size         = 2
              max_size         = 2
              desired_capacity = 2
              launch_template {{ id = aws_launch_template.web.id }}
            }}
            {more}
            """,
            encoding="utf-8",
        )
        return version(parse_stack(tmp_path / folder, ParseOptions()))

    vpcs = "".join(
        f'resource "aws_vpc" "v{i}" {{ cidr_block = "10.{i}.0.0/16" }}\n' for i in (1, 2)
    )
    before, after = group("a", "m6i.large"), group("b", "c6i.large", vpcs)
    change = explain(before, after)
    assert_adds_up(change)
    (cause,) = steps(change, "change")
    (moved,) = steps(change, "follow")
    assert cause.why == "instance_type: m6i.large to c6i.large"
    assert moved.caused_by == cause.id
    assert moved.title == "web costs less"
    assert moved.why.startswith("Instance hours: $0.1")
    assert moved.why.endswith(" per hour")
    back = explain(after, before)
    assert [s.title for s in steps(back, "follow")] == ["web costs more"]


def test_the_load_definition_is_a_cause_of_its_own() -> None:
    before = version(shop(), shop_load())
    after = version(shop(), shop_load(uploads_per_user="0.3", orders_per_user="0.1"))
    change = explain(before, after)
    assert_adds_up(change)
    assert {s.kind for s in change.steps} == {"load"}
    # One key at a time, so each step names the key behind it.
    assert {s.why for s in change.steps} == {
        "uploads_per_user: 0.15 to 0.3",
        "orders_per_user: 0.05 to 0.1",
    }
    assert explain(before, after, same_inputs=True).steps == []


def test_code_and_load_together_keep_their_own_steps() -> None:
    after = version(
        without(changed(shop(), LOGS, retention_in_days=14), "aws_instance.api[3]"),
        shop_load(daily_active_users="60000"),
    )
    change = explain(version(shop(), shop_load()), after)
    assert_adds_up(change)
    assert {s.kind for s in change.steps} == {"load", "change", "remove", "follow"}
    kinds = [s.kind for s in change.steps]
    assert kinds.index("remove") > max(i for i, k in enumerate(kinds) if k == "load")
    assert "holds up to 126,956 users, down from 169,274" in change.summary


def test_reading_a_comparison_backwards_turns_every_step_round() -> None:
    other = without(
        changed(changed(shop(), LOGS, retention_in_days=14), DB, multi_az=False),
        "aws_instance.api[3]",
        "aws_instance.worker[1]",
    )
    one = version(shop(), shop_load())
    two = version(other, shop_load())
    there, back = explain(one, two), explain(two, one)
    assert_adds_up(there)
    assert_adds_up(back)
    assert back.delta_usd == -there.delta_usd
    turned = {"add": "remove", "remove": "add"}
    assert sorted((s.usd, s.kind) for s in there.steps if s.usd is not None) == sorted(
        (-s.usd, turned.get(s.kind, s.kind)) for s in back.steps if s.usd is not None
    )


def test_the_order_of_files_does_not_matter() -> None:
    after = without(changed(shop(), LOGS, retention_in_days=14), "aws_instance.api[3]")
    turned = after.model_copy(
        update={
            "resources": list(reversed(after.resources)),
            "edges": list(reversed(after.edges)),
        }
    )
    one = explain(version(shop(), shop_load()), version(after, shop_load()))
    two = explain(version(shop(), shop_load()), version(turned, shop_load()))
    assert one == two


def test_the_order_of_blocks_does_not_matter() -> None:
    def disks(*blocks: tuple[str, int]) -> ParsedStack:
        listed = [{"device_name": name, "volume_size": size} for name, size in blocks]
        return changed(shop(), "aws_instance.api[0]", ebs_block_device=listed)

    before = version(disks(("/dev/sdf", 100), ("/dev/sdg", 8), ("/dev/sdh", 20)))
    turned = explain(before, version(disks(("/dev/sdh", 20), ("/dev/sdf", 100), ("/dev/sdg", 8))))
    assert turned.steps == []
    assert turned.resources == []
    grown = explain(before, version(disks(("/dev/sdg", 8), ("/dev/sdh", 50), ("/dev/sdf", 100))))
    (step,) = grown.steps
    assert [(a.name, a.before, a.after) for a in step.attributes] == [
        ("ebs_block_device[1].volume_size", 20, 50)
    ]


def test_the_order_of_keys_in_a_json_text_does_not_matter() -> None:
    def policy(text: str) -> ParsedStack:
        return changed(shop(), "aws_sqs_queue.jobs", policy=text)

    before = version(policy('{"Version": "1", "Statement": [{"Effect": "Allow", "Action": "a"}]}'))
    turned = policy('{"Statement":[{"Action":"a","Effect":"Allow"}],"Version":"1"}')
    assert explain(before, version(turned)).resources == []
    other = policy('{"Statement":[{"Action":"b","Effect":"Allow"}],"Version":"1"}')
    (resource,) = explain(before, version(other)).resources
    assert [a.name for a in resource.attributes] == ["policy"]


def test_a_rename_is_not_an_edit() -> None:
    names = {
        "aws_db_instance.primary": "module.data.aws_db_instance.orders",
        "aws_sqs_queue.jobs": "aws_sqs_queue.work",
        "aws_elasticache_cluster.cache": "module.data.aws_elasticache_cluster.sessions",
    }
    change = explain(version(shop(), shop_load()), version(renamed(shop(), names), shop_load()))
    assert change.match.renamed == 3
    assert change.match.only_before == change.match.only_after == 0
    assert change.steps == []
    assert change.delta_usd == 0


def test_a_renamed_and_edited_resource_is_one_edit() -> None:
    after = renamed(changed(shop(), DB, multi_az=False), {DB: "aws_db_instance.orders"})
    change = explain(version(shop(), shop_load()), version(after, shop_load()))
    assert_adds_up(change)
    edits = [s for s in change.steps if s.kind in ("add", "remove", "change")]
    assert [s.kind for s in edits] == ["change"]
    assert edits[0].title.endswith("no longer has a standby")
    (resource,) = [r for r in change.resources if r.status == "changed"]
    assert resource.before_address == DB
    assert resource.address == "aws_db_instance.orders"


def test_another_framework_is_the_same_shop() -> None:
    """The Terraform and the Ansible version declare the same 43 things at the same price."""
    change = explain(version(shop(), shop_load()), version(shop("ansible"), shop_load()))
    assert change.match.matched == change.match.renamed == 43
    assert change.match.only_before == change.match.only_after == 0
    assert change.steps == []
    assert change.delta_usd == 0
    (base,) = change.deployments
    assert (base.framework_before, base.framework_after) == ("terraform", "ansible")
    assert change.summary.startswith("base is written in Ansible now, not in Terraform.")


def test_an_edit_made_on_the_way_to_another_framework_is_found() -> None:
    moved = shop("ansible")
    address = next(r.address for r in moved.resources if r.address.endswith("api_instances"
                   ".aws_instance[3]"))  # fmt: skip
    change = explain(version(shop(), shop_load()), version(without(moved, address), shop_load()))
    assert_adds_up(change)
    edits = [s for s in change.steps if s.kind in ("add", "remove", "change")]
    assert [(s.kind, s.count) for s in edits] == [("remove", 1)]


def test_a_stored_price_that_this_release_prices_better_is_not_new_spending() -> None:
    stored = shop_evaluator().evaluate(
        shop(), version(shop()).scenario, shop_load(), with_sweep=False
    )
    lines = [i for i in stored.estimate.line_items if i.address != "aws_eip.nat"]
    gone = sum(
        i.monthly_usd
        for i in stored.estimate.line_items
        if i.address == "aws_eip.nat" and i.monthly_usd is not None
    )
    totals = stored.estimate.totals.model_copy(
        update={"total_usd": stored.estimate.totals.total_usd - gone}
    )
    states = {**stored.estimate.resource_states, "aws_eip.nat": ResourceState.UNPRICED}
    old = stored.model_copy(
        update={
            "estimate": stored.estimate.model_copy(
                update={"line_items": lines, "totals": totals, "resource_states": states}
            )
        }
    )
    change = explain(version(shop(), shop_load(), evaluation=old), version(shop(), shop_load()))
    assert_adds_up(change)
    (step,) = change.steps
    assert step.kind == "priced"
    assert step.title == "nat public IP was always there"
    assert step.usd == gone == Decimal("3.650")
    assert "for the first time" in change.summary


def test_many_edits_are_grouped_and_still_add_up() -> None:
    stack = shop()
    names = {}
    for i, r in enumerate(stack.resources):
        if r.mode == "managed":
            names[r.address] = i
    after = stack
    for address in names:
        after = changed(after, address, note=f"edited {address}")
    more = [
        next(r for r in stack.resources if r.address == LOGS).model_copy(
            update={"address": f"module.m{i % 3}.aws_eip.x{i}", "type": "aws_eip", "name": f"x{i}"}
        )
        for i in range(60)
    ]
    after = after.model_copy(update={"resources": [*after.resources, *more]})
    change = explain(version(stack, shop_load()), version(after, shop_load()))
    assert_adds_up(change)
    assert change.grouped
    assert len([s for s in change.steps if s.kind != "follow"]) <= 40
    added = [s for s in change.steps if s.title.startswith("module m")]
    assert sum(s.count for s in added) == 60


def test_the_life_of_one_resource() -> None:
    at = datetime(2026, 12, 1, tzinfo=UTC)
    smaller = changed(shop(), LOGS, retention_in_days=14)
    moved = renamed(smaller, {LOGS: "module.api.aws_cloudwatch_log_group.api"})
    versions = [
        ("1", at, version(without(shop(), LOGS), shop_load())),
        ("2", at + timedelta(days=1), version(shop(), shop_load())),
        ("3", at + timedelta(days=2), version(smaller, shop_load())),
        ("4", at + timedelta(days=3), version(moved, shop_load())),
        ("5", at + timedelta(days=4), version(without(moved, "module.api.aws_cloudwatch_log_group"
                                                             ".api"), shop_load())),
    ]  # fmt: skip
    life = resource_history(versions, "module.api.aws_cloudwatch_log_group.api")
    assert [(v.version, v.status) for v in life] == [
        ("2", "added"),
        ("3", "changed"),
        ("4", "same"),
        ("5", "removed"),
    ]
    assert life[1].title == "api logs kept for less time"
    assert life[0].usd is not None
    assert life[1].usd is not None
    assert life[0].usd > life[1].usd
