"""Following one action through every deployment and cloud."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest
from load.test_handoffs import BASE, INFERRED, LOAD, PHOTOS, evaluate, system
from support.history import BASELINE, shop, shop_evaluator, shop_load

from stackweight.history.flow import Flow, FlowHop, flow
from stackweight.history.flow_walk import MOST_HOPS
from stackweight.load.definitions import compile_definitions
from stackweight.models.parsed_stack import ParsedStack
from stackweight.scenario.evaluator import Evaluation

ON_AZURE = """
provider "azurerm" {
  features {}
}
resource "azurerm_storage_account" "thumbs" {
  name                     = "shopthumbs"
  resource_group_name      = "photos"
  location                 = "centralindia"
  account_tier             = "Standard"
  account_replication_type = "LRS"
}
"""


@pytest.fixture(scope="module")
def shop_run() -> tuple[ParsedStack, Evaluation]:
    stack = shop()
    return stack, shop_evaluator().evaluate(stack, BASELINE, shop_load(), with_sweep=False)


def hops_of(found: Flow, kind: str = "resource") -> list[FlowHop]:
    return [h for h in found.hops if h.kind == kind]


def cost_of(evaluation: Evaluation, action: str) -> Decimal:
    assert evaluation.load is not None
    division = evaluation.load.division
    assert division.usd_per_month is not None
    row = division.usd_per_month[division.actions.index(action)]
    return sum(row, Decimal(0))


def _of(evaluation: Evaluation) -> list[str]:
    assert evaluation.load is not None
    return evaluation.load.division.actions


def test_every_dollar_of_an_action_is_on_one_of_its_hops(
    shop_run: tuple[ParsedStack, Evaluation],
) -> None:
    stack, evaluation = shop_run
    assert evaluation.load is not None
    assert not evaluation.load.handoffs
    for action in evaluation.load.division.actions:
        found = flow(evaluation, action, stack=stack)
        assert float(found.total_usd) == pytest.approx(float(cost_of(evaluation, action)))
        parts = [h.usd for h in found.hops if h.usd is not None]
        assert found.total_usd == sum(parts, Decimal(0))
        known = {h.id for h in found.hops}
        assert all(h.parent in known for h in found.hops if h.level)
        assert found.hops[0].parent is None


def test_the_flow_goes_on_in_the_other_deployment(tmp_path: Path) -> None:
    stack = system(tmp_path, infra=BASE, photos=PHOTOS)
    evaluation = evaluate(stack, LOAD)
    found = flow(evaluation, "share_photo", stack=stack)
    assert found.title == "Share photo"
    assert found.actions == ["share_photo", "resize"]
    got = [(h.level, h.label, h.deployment, round(h.calls, 6), h.waits) for h in found.hops]
    assert got == [
        (0, "api", "base", 1, True),
        (1, "media", "base", 1, True),
        (1, "events", "base", 3, False),
        (2, "resize", "photos", 3, False),
        (3, "media", "base", 3, False),
    ]
    whole = cost_of(evaluation, "share_photo") + cost_of(evaluation, "resize")
    assert float(found.total_usd) == pytest.approx(float(whole))
    assert found.waited_ms == pytest.approx(70)
    assert found.per_s == pytest.approx(10 * 1000 / 86400)
    assert found.calls_per_s == pytest.approx(found.per_s * 11)


def test_work_shared_with_another_action_is_divided(tmp_path: Path) -> None:
    text = LOAD + (
        "  import_photo:\n    rate: \"drivers.photos * drivers.users\"\n"
        "    runs_on: infra:aws_lambda_function.api\n    ops: {cpu_ms: 1}\n"
        "    then: [{action: resize, through: infra:aws_sqs_queue.events}]\n"
    )  # fmt: skip
    evaluation = evaluate(system(tmp_path, infra=BASE, photos=PHOTOS), text)
    whole = sum((cost_of(evaluation, a) for a in _of(evaluation)), Decimal(0))
    shared, imported = flow(evaluation, "share_photo"), flow(evaluation, "import_photo")
    ends = [f.hops[-1] for f in (shared, imported)]
    assert ends[0].calls == 3
    assert ends[1].calls == 1
    assert ends[0].usd is not None
    assert ends[1].usd is not None
    assert float(ends[0].usd) == pytest.approx(3 * float(ends[1].usd))
    assert float(shared.total_usd + imported.total_usd) == pytest.approx(float(whole))


def test_ten_times_as_often(shop_run: tuple[ParsedStack, Evaluation]) -> None:
    """What is paid by the hour stays, what is paid by volume follows; limits fill up."""
    stack, evaluation = shop_run
    once = flow(evaluation, stack=stack)
    more = flow(evaluation, once.action, 10, stack=stack)
    assert more.per_s == pytest.approx(10 * once.per_s)
    for a, b in zip(once.hops, more.hops, strict=True):
        if a.usd is not None and b.usd is not None:
            assert a.usd <= b.usd <= a.usd * 10
            if a.fixed:
                assert b.usd == a.usd
        same = a.limit is not None and b.limit is not None and a.limit.title == b.limit.title
        if same and a.used is not None and a.own_used is not None and b.used is not None:
            assert b.used == pytest.approx(a.used + 9 * a.own_used)
    over = {h.id: h.used or 0 for h in more.hops if h.id in more.over}
    assert [over[i] for i in more.over] == sorted(over.values(), reverse=True)


def test_a_crossing_between_clouds_is_a_hop(tmp_path: Path) -> None:
    text = LOAD.partition("    then:")[0] + (
        "        - {do: object_put, to: photos:azurerm_storage_account.thumbs, send: 10MB}\n"
    )
    stack = system(tmp_path, infra=BASE, photos=ON_AZURE)
    evaluation = evaluate(stack, text)
    found = flow(evaluation, "share_photo", stack=stack)
    (crossing,) = hops_of(found, "crossing")
    assert crossing.label == "AWS ap-south-1 to Azure centralindia"
    assert crossing.adds_ms is not None
    assert 3 <= crossing.adds_ms <= 6
    assert "Mumbai" in crossing.detail
    after = next(h for h in found.hops if h.parent == crossing.id)
    assert (after.label, after.deployment, after.provider) == ("thumbs", "photos", "azure")
    assert after.adds_ms == 50
    assert float(found.total_usd) == pytest.approx(float(cost_of(evaluation, "share_photo")))
    assert crossing.usd is None or crossing.usd > 0


def test_what_the_code_shows_is_said(tmp_path: Path) -> None:
    stack = system(tmp_path, infra=BASE, photos=PHOTOS)
    found = flow(evaluate(stack, INFERRED), "share_photo", stack=stack)
    assert [(h.level, h.label) for h in found.hops] == [
        (0, "api"),
        (1, "events"),
        (2, "resize"),
        (3, "media"),
    ]
    assert any("Resize is started by the code" in n for n in found.notes)


def test_many_ways_to_the_same_work_are_cut(tmp_path: Path) -> None:
    """Twelve steps that split in two and meet again are 4,096 ways."""
    text = (
        'version: 1\nactions:\n  start: {rate: "1", ops: {api_request: 1}, then: [{action: a0}]}\n'
    )
    for i in range(12):
        for side in "bc":
            to = f"[{{action: a{i + 1}}}]" if i < 11 else "[]"
            text += (
                f"  {side}{i}: {{runs_on: photos:aws_lambda_function.resize, then: {to},"
                " request: {steps: [{do: compute, time: 1ms}]}}\n"
            )
        text += (
            f"  a{i}: {{runs_on: photos:aws_lambda_function.resize, then: [{{action: b{i}}},"
            f" {{action: c{i}}}], request: {{steps: [{{do: compute, time: 1ms}}]}}}}\n"
        )
    text += "relations: [{op: api_request, to: infra:aws_lambda_function.api}]\n"
    evaluation = evaluate(system(tmp_path, infra=BASE, photos=PHOTOS), text)
    found = flow(evaluation, "start")
    assert len(found.hops) <= MOST_HOPS + 50
    assert any("Only the first" in n for n in found.notes)


def test_the_numbers_behind_the_rate(shop_run: tuple[ParsedStack, Evaluation]) -> None:
    text = LOAD
    definitions = compile_definitions(text)
    stack, evaluation = shop_run
    del stack
    with pytest.raises(ValueError, match="no action named 'nothing'"):
        flow(evaluation, "nothing")
    with pytest.raises(ValueError, match="scale"):
        flow(evaluation, scale=0)
    assert definitions.rates["share_photo"].references == {"drivers.photos", "drivers.users"}


def test_inputs(tmp_path: Path) -> None:
    stack = system(tmp_path, infra=BASE, photos=PHOTOS)
    definitions = compile_definitions(LOAD)
    found = flow(evaluate(stack, definitions), definitions=definitions, stack=stack)
    assert found.action == "share_photo"
    assert [(i.name, i.title, i.value) for i in found.inputs] == [
        ("photos", "Photos", 10),
        ("users", "Users", 1000),
    ]
    assert Flow.model_validate_json(found.model_dump_json()) == found


def test_the_answer_at_the_peak_comes_with_the_flow(
    shop_run: tuple[ParsedStack, Evaluation],
) -> None:
    stack, evaluation = shop_run
    assert evaluation.load is not None
    peak = {one.action: one for one in evaluation.load.latency if one.load == "peak"}
    found = flow(evaluation, stack=stack)
    assert found.answer == peak[found.action]
    # At another rate the queues are other ones, and these figures would be wrong.
    assert flow(evaluation, stack=stack, scale=2).answer is None
