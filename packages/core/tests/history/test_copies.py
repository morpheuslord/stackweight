"""The photo shop: a base, a function in its own deployment, an archive on Azure, a test copy."""

from __future__ import annotations

import shutil
from decimal import Decimal
from pathlib import Path

import pytest
from support.fixture_snapshot import PHOTO_SHOP, photo_shop_snapshots
from support.history import benchmarks, catalog

from stackweight.estimate.model import ResourceState
from stackweight.history.capacity import evaluation_capacity
from stackweight.history.copies import copy_names, evaluate_copies
from stackweight.history.explain import Version, explain
from stackweight.history.flow import flow
from stackweight.history.system import SystemSettings, arrange
from stackweight.history.traffic import traffic_between
from stackweight.history.words import labels_of
from stackweight.load.definitions import CompiledDefinitions, compile_definitions
from stackweight.load.rename import rename_targets
from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.pricing.snapshot_source import SnapshotPriceSource
from stackweight.scenario.evaluator import Evaluator
from stackweight.scenario.model import Scenario

BASELINE = Scenario(name="baseline", is_baseline=True)


@pytest.fixture(scope="module")
def evaluator(tmp_path_factory: pytest.TempPathFactory) -> Evaluator:
    prices = photo_shop_snapshots(tmp_path_factory.mktemp("prices"))
    return Evaluator(catalog(), SnapshotPriceSource.load(prices), benchmarks())


@pytest.fixture(scope="module")
def system() -> ParsedStack:
    read = parse_stack(PHOTO_SHOP, ParseOptions())
    return arrange(read, SystemSettings(roles={"staging": "copy"}))


@pytest.fixture(scope="module")
def load() -> CompiledDefinitions:
    return compile_definitions((PHOTO_SHOP / "load.yaml").read_text(encoding="utf-8"))


def test_a_copy_has_its_own_total_and_limits(
    evaluator: Evaluator, system: ParsedStack, load: CompiledDefinitions
) -> None:
    live = evaluator.evaluate(system, BASELINE, load, with_sweep=False)
    addresses = {i.address.partition(":")[0] for i in live.estimate.line_items}
    assert addresses == {"infra", "photos", "archive", "adjustment.aws"}
    (copy,) = evaluate_copies(evaluator, system, BASELINE, load)
    assert (copy.name, copy.copy_of) == ("staging", None)
    assert Decimal(0) < copy.evaluation.estimate.totals.total_usd < live.estimate.totals.total_usd
    held = [
        evaluation_capacity(e, load, BASELINE, s)
        for e, s in ((live, system), (copy.evaluation, copy.stack))
    ]
    assert held[0] is not None
    assert held[1] is not None
    assert held[0].holds_users is not None
    # One server instead of two holds half the users.
    assert held[1].holds_users == pytest.approx(held[0].holds_users / 2)


def test_what_misses_only_a_part_is_told_apart_from_what_has_no_price(
    evaluator: Evaluator, system: ParsedStack, load: CompiledDefinitions
) -> None:
    now = Version(system, load, BASELINE, evaluator)
    after = explain(now, now).after
    estimate = evaluator.evaluate(system, BASELINE, load, with_sweep=False).estimate
    whole = set(after.unpriced) - set(after.partly_priced)
    assert len(whole) == estimate.coverage.counts[ResourceState.UNPRICED]
    assert {"api-1", "api-2"} <= set(after.partly_priced) <= set(after.unpriced)


def test_work_nothing_in_the_copy_does_is_not_done(
    evaluator: Evaluator, system: ParsedStack, load: CompiledDefinitions
) -> None:
    """The copy has no function, so no photo is fetched for it and sent anywhere."""
    (copy,) = evaluate_copies(evaluator, system, BASELINE, load)
    assert copy.evaluation.load is not None
    per_s = 200000 * 2 / 86400
    usage = copy.evaluation.load.usage["staging:aws_s3_bucket.media"]
    assert usage["put_requests_per_month"] == pytest.approx(per_s * 730 * 3600)
    lost = {u.target for u in copy.evaluation.load.routing.unserved}
    assert "aws_lambda_function.resize" in lost
    sources = {f.source for f in copy.evaluation.load.routing.flows}
    assert not any("resize" in s for s in sources)


def test_the_copy_of_each_resource_is_found(system: ParsedStack) -> None:
    names = copy_names(system, "staging")
    assert names["infra:aws_s3_bucket.media"] == "staging:aws_s3_bucket.media"
    assert names["aws_s3_bucket.media"] == "staging:aws_s3_bucket.media"
    assert "photos:aws_lambda_function.resize" not in names


def test_a_photo_is_followed_to_the_other_cloud(
    evaluator: Evaluator, system: ParsedStack, load: CompiledDefinitions
) -> None:
    """The definition names nothing by deployment: each name fits only one live resource."""
    live = evaluator.evaluate(system, BASELINE, load, with_sweep=False)
    found = flow(live, "share_photo", stack=system, definitions=load)
    names = [(h.level, h.kind, h.label, h.deployment) for h in found.hops]
    assert names == [
        (0, "resource", "api", "base"),
        (1, "resource", "media", "base"),
        (1, "resource", "shop-primary", "base"),
        (1, "resource", "events", "base"),
        (2, "resource", "resize", "photos"),
        (3, "resource", "media", "base"),
        (3, "resource", "media", "base"),
        (3, "crossing", "AWS ap-south-1 to Azure centralindia", None),
        (4, "resource", "photos", "archive"),
    ]
    crossing = next(h for h in found.hops if h.kind == "crossing")
    # 24.3 TB a month leave AWS for the archive; that is what the crossing costs.
    assert crossing.usd is not None
    out = [
        i.monthly_usd
        for i in live.estimate.line_items
        if i.flow is not None and i.flow.target == "archive:azurerm_storage_account.photos"
    ]
    assert [float(crossing.usd)] == pytest.approx([float(x) for x in out if x is not None])


def test_a_reply_without_a_load_balancer_is_data_to_the_internet(
    evaluator: Evaluator, system: ParsedStack, load: CompiledDefinitions
) -> None:
    live = evaluator.evaluate(system, BASELINE, load, with_sweep=False)
    assert live.load is not None
    sent = [f for f in live.load.routing.flows if f.target == "internet"]
    assert {f.source for f in sent} == {"infra:aws_instance.api[0]", "infra:aws_instance.api[1]"}
    replies = 200000 * (60 * 40_000 + 2 * 1000) / 86400 * 730 * 3600
    assert sum(f.bytes_per_month for f in sent) == pytest.approx(replies)
    assert not [f for f in live.load.routing.flows if f.source == f.target]


def test_a_definition_can_be_renamed_twice(load: CompiledDefinitions) -> None:
    """A comparison gives the earlier names later ones; the evaluator then adds deployments."""
    once = rename_targets(load, {"aws_s3_bucket.media": "aws_s3_bucket.photos"})
    twice = rename_targets(once, {"aws_s3_bucket.photos": "infra:aws_s3_bucket.photos"})
    text = twice.doc.model_dump_json()
    assert "infra:aws_s3_bucket.photos" in text
    assert "aws_s3_bucket.media" not in text
    assert twice.source == load.source
    assert rename_targets(twice, {"aws_vpc.main": "aws_vpc.other"}) is twice


def test_a_deployment_added_beside_a_single_one_takes_none_of_its_load(
    evaluator: Evaluator, load: CompiledDefinitions, tmp_path: Path
) -> None:
    """The definition says ``aws_s3_bucket.media``, and the new deployment has one too.

    With one deployment nobody names it, so a step on the way must not read the name as the new
    deployment's bucket: it would look as if the load moved there and back.
    """
    for name in ("infra", "staging"):
        shutil.copytree(PHOTO_SHOP / name, tmp_path / name)
    both = parse_stack(tmp_path, ParseOptions())
    shutil.rmtree(tmp_path / "staging")
    alone = parse_stack(tmp_path, ParseOptions())
    change = explain(
        Version(alone, load, BASELINE, evaluator), Version(both, load, BASELINE, evaluator)
    )
    assert not [s.title for s in change.steps if s.kind == "follow" and abs(s.usd or 0) >= 1]
    assert {s.label for s in change.steps if s.kind == "add"} >= {"api-1 in staging"}


def test_the_day_is_told_as_a_share_of_the_peak(evaluator: Evaluator, system: ParsedStack) -> None:
    text = (PHOTO_SHOP / "load.yaml").read_text(encoding="utf-8")
    hours = [0.25] * 8 + [1.0] * 8 + [1.75] * 8
    for added, day in ((f"\ntime_profile: {hours}\n", [h / 3 for h in hours]), ("", [])):
        side = Version(system, compile_definitions(text + added), BASELINE, evaluator)
        (scene,) = explain(side, side).scenes
        assert scene.day == pytest.approx(day)  # the file says that the peak is three times


def test_traffic_is_counted_at_the_peak_between_the_real_parts(
    evaluator: Evaluator, system: ParsedStack, load: CompiledDefinitions
) -> None:
    result = evaluator.evaluate(system, BASELINE, load, with_sweep=False).load
    found = {(t.source, t.target): t for t in traffic_between(None, result)}
    api, db = "infra:aws_instance.api[0]", "infra:aws_db_instance.primary"
    # 62 calls a day for each of 200,000 users, three times as many at the peak, on two servers;
    # each makes one call to the database.
    assert found[api, db].after_per_s == pytest.approx(200_000 * 62 / 86_400 * 3 / 2)
    assert found[api, db].before_per_s is None
    assert found[api, db].unit == "requests"  # reads and writes together
    archive = found["photos:aws_lambda_function.resize", "archive:azurerm_storage_account.photos"]
    assert (archive.unit, archive.after_per_s) == (
        "writes",
        pytest.approx(200_000 * 2 / 86_400 * 3),
    )


def test_a_deployment_that_goes_had_the_price_it_was_recorded_with(
    evaluator: Evaluator, load: CompiledDefinitions
) -> None:
    """The base alone names no deployment, so ``aws_lambda_function.resize`` must still be found."""
    alone = parse_stack(PHOTO_SHOP / "infra", ParseOptions())
    whole = arrange(
        parse_stack(PHOTO_SHOP, ParseOptions()), SystemSettings(roles={"staging": "copy"})
    )
    stored = evaluator.evaluate(whole, BASELINE, load, with_sweep=False)
    change = explain(
        Version(whole, load, BASELINE, evaluator, stored),
        Version(alone, load, BASELINE, evaluator),
    )
    assert {s.kind for s in change.steps} <= {"remove", "follow"}
    resize = next(s for s in change.steps if s.title == "resize removed")
    assert resize.usd is not None
    assert resize.usd < -100


def test_a_limit_is_the_same_one_after_its_folder_got_a_name(
    evaluator: Evaluator, load: CompiledDefinitions
) -> None:
    alone = parse_stack(PHOTO_SHOP / "infra", ParseOptions())
    whole = parse_stack(PHOTO_SHOP, ParseOptions())
    stored = evaluator.evaluate(alone, BASELINE, load, with_sweep=False)
    change = explain(
        Version(alone, load, BASELINE, evaluator, stored), Version(whole, load, BASELINE, evaluator)
    )
    (scene,) = change.scenes
    assert scene.before.first is not None
    assert scene.after.first is not None
    assert scene.before.first.address == scene.after.first.address == "infra:aws_instance.api"


def test_several_like_servers_of_one_deployment_are_named_as_people_would(
    evaluator: Evaluator, load: CompiledDefinitions, tmp_path: Path
) -> None:
    shutil.copytree(PHOTO_SHOP, tmp_path / "shop")
    before = parse_stack(tmp_path / "shop", ParseOptions())
    main = tmp_path / "shop" / "infra" / "main.tf"
    main.write_text(main.read_text().replace("count         = 2", "count         = 3"))
    after = parse_stack(tmp_path / "shop", ParseOptions())
    change = explain(
        Version(before, load, BASELINE, evaluator), Version(after, load, BASELINE, evaluator)
    )
    titles = [s.title for s in change.steps]
    assert "api-3 added" in titles
    assert [t for t in titles if t.startswith("2 api servers in base")], titles


def test_a_stack_of_an_older_release_names_its_folders(system: ParsedStack) -> None:
    """1.0.1 kept no deployments, only the folder in front of each address."""
    old = [r.model_copy(update={"deployment": None}) for r in system.resources]
    labels = labels_of(old)
    assert labels["staging:aws_instance.api[0]"] == "api-1 in staging"
    assert labels["infra:aws_instance.api[0]"] == "api-1 in infra"
