"""Work that actions hand to each other: written with ``then`` or shown by the code."""

from __future__ import annotations

from pathlib import Path
from textwrap import dedent

import pytest
from support.history import shop_evaluator

from stackweight.load.definitions import CompiledDefinitions, DefinitionError, compile_definitions
from stackweight.load.schedules import runs_per_second
from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.scenario.evaluator import Evaluation
from stackweight.scenario.model import Scenario
from stackweight.units import SECONDS_PER_MONTH

BASE = """
provider "aws" { region = "ap-south-1" }
resource "aws_lambda_function" "api" {
  function_name = "shop-api"
  memory_size   = 512
}
resource "aws_sqs_queue" "events" { name = "shop-events" }
resource "aws_s3_bucket" "media" { bucket = "shop-media" }
"""
PHOTOS = """
provider "aws" { region = "ap-south-1" }
data "aws_sqs_queue" "events" { name = "shop-events" }
resource "aws_lambda_function" "resize" {
  function_name = "shop-resize"
  memory_size   = 1024
}
resource "aws_lambda_event_source_mapping" "resize" {
  event_source_arn = data.aws_sqs_queue.events.arn
  function_name    = aws_lambda_function.resize.arn
  batch_size       = 10
}
"""

LOAD = """
version: 1
drivers:
  users: {kind: count, value: 1000}
  photos: {kind: rate, value: 10, per: users, every: day}
actions:
  share_photo:
    rate: "drivers.photos * drivers.users"
    request:
      at: infra:aws_lambda_function.api
      body: 100KB
      steps:
        - {do: compute, time: 20ms}
        - {do: object_put, to: infra:aws_s3_bucket.media, send: 100KB}
    then:
      - {action: resize, times: 3, through: infra:aws_sqs_queue.events}
  resize:
    runs_on: photos:aws_lambda_function.resize
    request:
      steps:
        - {do: compute, time: 300ms}
        - {do: object_put, to: infra:aws_s3_bucket.media, send: 10KB}
"""


def system(root: Path, **files: str) -> ParsedStack:
    for name, text in files.items():
        (root / name).mkdir(parents=True, exist_ok=True)
        (root / name / "main.tf").write_text(dedent(text), encoding="utf-8")
    return parse_stack(root, ParseOptions())


def evaluate(stack: ParsedStack, load: str | CompiledDefinitions) -> Evaluation:
    definitions = compile_definitions(load) if isinstance(load, str) else load
    return shop_evaluator().evaluate(stack, Scenario(name="b"), definitions, with_sweep=False)


def rates(evaluation: Evaluation) -> dict[str, float]:
    assert evaluation.load is not None
    return {r.action: r.per_s_avg for r in evaluation.load.requests}


def test_an_action_runs_as_often_as_it_is_handed_work(tmp_path: Path) -> None:
    found = evaluate(system(tmp_path, infra=BASE, photos=PHOTOS), LOAD)
    each = 10 * 1000 / 86400
    assert rates(found) == pytest.approx({"share_photo": each, "resize": 3 * each})
    assert found.load is not None
    (handoff,) = found.load.handoffs
    assert (handoff.source, handoff.target, handoff.runs) == ("share_photo", "resize", 3)
    assert handoff.through == ["infra:aws_sqs_queue.events"]
    assert not handoff.waits
    assert not [d for d in found.load.diagnostics if d.path.endswith("rate")]
    # One request to send each message, one to receive it and one to delete it.
    usage = found.load.usage["infra:aws_sqs_queue.events"]
    assert usage["requests_per_month"] == pytest.approx(9 * each * SECONDS_PER_MONTH)


def test_the_cost_of_work_handed_over_is_in_the_total(tmp_path: Path) -> None:
    stack = system(tmp_path, infra=BASE, photos=PHOTOS)
    without = LOAD.replace("times: 3", "times: 0")
    more, less = evaluate(stack, LOAD), evaluate(stack, without)
    assert more.load is not None
    function = more.load.usage["photos:aws_lambda_function.resize"]
    assert function["invocations_per_month"] == pytest.approx(
        3 * 10 * 1000 / 86400 * SECONDS_PER_MONTH
    )
    assert less.load is not None
    assert not less.load.usage.get("photos:aws_lambda_function.resize", {}).get(
        "invocations_per_month"
    )


def test_a_chain_multiplies_along_the_way(tmp_path: Path) -> None:
    longer = (
        LOAD
        + """
    then: [{action: tell, times: 25, batch: 5, share: 0.5}]
  tell:
    runs_on: photos:aws_lambda_function.resize
    request: {steps: [{do: compute, time: 5ms}]}
"""
    )
    found = rates(evaluate(system(tmp_path, infra=BASE, photos=PHOTOS), longer))
    assert found["tell"] == pytest.approx(found["share_photo"] * 3 * 25 / 5 * 0.5)


def test_a_step_can_hand_over_the_work(tmp_path: Path) -> None:
    text = LOAD.replace(
        "        - {do: object_put, to: infra:aws_s3_bucket.media, send: 100KB}\n",
        "        - {do: queue_message, to: infra:aws_sqs_queue.events, send: 2KB, times: 2,\n"
        "           then: [{action: resize, times: 3}]}\n",
    ).replace("      - {action: resize, times: 3, through: infra:aws_sqs_queue.events}\n", "")
    text = text.replace("    then:\n  resize:", "  resize:")
    found = evaluate(system(tmp_path, infra=BASE, photos=PHOTOS), text)
    each = 10 * 1000 / 86400
    assert rates(found)["resize"] == pytest.approx(6 * each)
    assert found.load is not None
    usage = found.load.usage["infra:aws_sqs_queue.events"]
    # The step sends 2 messages; each of the 6 runs receives and deletes.
    assert usage["requests_per_month"] == pytest.approx((2 + 12) * each * SECONDS_PER_MONTH)


def test_waiting_for_the_work_takes_as_long_as_the_work(tmp_path: Path) -> None:
    stack = system(tmp_path, infra=BASE, photos=PHOTOS)
    waits = LOAD.replace("times: 3,", "times: 3, wait: true,")
    apart, together = evaluate(stack, LOAD), evaluate(stack, waits)
    assert apart.load is not None
    assert together.load is not None
    ms = {r.action: r.handler_ms for r in apart.load.requests}
    waited = {r.action: r.handler_ms for r in together.load.requests}
    assert waited["share_photo"] == pytest.approx(ms["share_photo"] + 3 * ms["resize"])
    parts = next(e for e in together.load.latency if e.action == "share_photo").parts
    assert "waiting for resize" in {p.name for p in parts}


def test_a_circle_is_refused_with_its_way_round() -> None:
    circle = LOAD + "    then: [{action: again}]\n  again:\n    runs_on: x\n    ops: {cpu_ms: 1}\n"
    circle += "    then: [{action: resize}]\n"
    with pytest.raises(DefinitionError) as error:
        compile_definitions(circle)
    message = str(error.value)
    assert "actions hand work around in a circle" in message
    assert "again -> resize -> again" in message or "resize -> again -> resize" in message


def test_fan_outs_that_multiply_without_end_are_refused() -> None:
    text = LOAD
    for name, onward in (("resize", "b"), ("b", "c"), ("c", "d")):
        text += f"    then: [{{action: {onward}, times: 1000000}}]\n" if name == "resize" else ""
        text += f"  {onward}:\n    runs_on: x\n    ops: {{cpu_ms: 1}}\n"
        if onward != "d":
            text += f"    then: [{{action: {chr(ord(onward) + 1)}, times: 1000000}}]\n"
    with pytest.raises(DefinitionError, match="one event sets off c more than 1,000,000,000,000"):
        compile_definitions(text)


@pytest.mark.parametrize(
    ("then", "message"),
    [
        ("{action: nobody}", "no action named 'nobody'"),
        ("{action: share_photo}", "say where it runs with 'runs_on'"),
    ],
)
def test_work_needs_somebody_to_do_it(then: str, message: str) -> None:
    with pytest.raises(DefinitionError, match=message):
        compile_definitions(LOAD + f"    then: [{then}]\n")


INFERRED = LOAD.replace(
    """    then:
      - {action: resize, times: 3, through: infra:aws_sqs_queue.events}
""",
    "",
).replace(
    "        - {do: object_put, to: infra:aws_s3_bucket.media, send: 100KB}\n",
    "        - {do: queue_message, to: infra:aws_sqs_queue.events, times: 2}\n",
)


def test_the_code_shows_what_starts_a_function(tmp_path: Path) -> None:
    """The queue of one deployment starts the function of another; nobody wrote that down."""
    found = evaluate(system(tmp_path, infra=BASE, photos=PHOTOS), INFERRED)
    assert found.load is not None
    (handoff,) = found.load.handoffs
    assert not handoff.written
    assert handoff.runs == 2
    assert "aws_sqs_queue.events starts aws_lambda_function.resize" in handoff.reason
    assert "assumed" in handoff.reason
    assert rates(found)["resize"] == pytest.approx(2 * 10 * 1000 / 86400)


def test_a_bucket_starts_a_function_through_a_topic_and_a_queue(tmp_path: Path) -> None:
    infra = (
        BASE
        + """
    resource "aws_sns_topic" "new" { name = "shop-new-photos" }
    resource "aws_s3_bucket_notification" "media" {
      bucket = aws_s3_bucket.media.id
      topic {
        topic_arn = aws_sns_topic.new.arn
        events    = ["s3:ObjectCreated:*"]
      }
    }
    resource "aws_sns_topic_subscription" "events" {
      topic_arn = aws_sns_topic.new.arn
      protocol  = "sqs"
      endpoint  = aws_sqs_queue.events.arn
    }
    """
    )
    text = INFERRED.replace(
        "{do: queue_message, to: infra:aws_sqs_queue.events, times: 2}",
        "{do: object_put, to: infra:aws_s3_bucket.media, send: 100KB}",
    ).replace("        - {do: object_put, to: infra:aws_s3_bucket.media, send: 10KB}\n", "")
    found = evaluate(system(tmp_path, infra=infra, photos=PHOTOS), text)
    assert found.load is not None
    (handoff,) = found.load.handoffs
    assert handoff.runs == 1
    assert handoff.way[1:] == ["infra:aws_sns_topic.new", "infra:aws_sqs_queue.events"]
    each = 10 * 1000 / 86400 * SECONDS_PER_MONTH
    usage = found.load.usage
    assert usage["infra:aws_sns_topic.new"] == {"publishes_per_month": pytest.approx(each)}
    assert usage["infra:aws_sqs_queue.events"]["requests_per_month"] == pytest.approx(3 * each)
    assert "aws_s3_bucket.media starts aws_sns_topic.new starts aws_sqs_queue.events" in (
        handoff.reason
    )


def test_a_schedule_gives_the_rate(tmp_path: Path) -> None:
    photos = (
        PHOTOS
        + """
    resource "aws_cloudwatch_event_rule" "night" { schedule_expression = "cron(0 2 * * ? *)" }
    resource "aws_cloudwatch_event_target" "night" {
      rule = aws_cloudwatch_event_rule.night.name
      arn  = aws_lambda_function.resize.arn
    }
    """
    )
    text = LOAD.replace(
        "      - {action: resize, times: 3, through: infra:aws_sqs_queue.events}\n", ""
    ).replace("    then:\n", "")
    found = evaluate(system(tmp_path, infra=BASE, photos=photos), text)
    assert rates(found)["resize"] == pytest.approx(1 / 86400)


def test_an_action_nothing_starts_is_said(tmp_path: Path) -> None:
    text = LOAD.replace(
        "      - {action: resize, times: 3, through: infra:aws_sqs_queue.events}\n", ""
    ).replace("    then:\n", "")
    compiled = compile_definitions(text)
    assert [w.path for w in compiled.warnings] == ["actions.resize.rate"]
    found = evaluate(system(tmp_path, infra=BASE, photos=PHOTOS), compiled)
    assert rates(found)["resize"] == 0


def test_a_call_to_another_cloud_takes_the_way_there_too(tmp_path: Path) -> None:
    azure = """
    provider "azurerm" {
      features {}
    }
    resource "azurerm_storage_account" "small" {
      name = "shopthumbs"
      resource_group_name = "photos"
      location = "centralindia"
      account_tier = "Standard"
      account_replication_type = "LRS"
    }
    """
    text = LOAD.partition("    then:")[0] + (
        "        - {do: object_put, to: photos:azurerm_storage_account.small, send: 10KB}\n"
        "        - {do: object_get, to: photos:azurerm_storage_account.small, receive: 10KB,"
        " wait: 90ms}\n"
    )
    found = evaluate(system(tmp_path, infra=BASE, photos=azure), text)
    assert found.load is not None
    (trace,) = found.load.requests
    near, far, measured = trace.steps[1:]
    assert near.distance_ms == 0
    assert 3 <= far.distance_ms <= 6  # Mumbai to Pune
    assert far.time_ms == pytest.approx(near.time_ms + far.distance_ms)
    assert (measured.distance_ms, measured.time_ms) == (0, 90)  # what was measured has it in it


@pytest.mark.parametrize(
    ("schedule", "a_month"),
    [
        ("rate(5 minutes)", 30.4167 * 24 * 12),
        ("rate(1 day)", 30.4167),
        ("cron(0 2 * * ? *)", 30.4167),
        ("cron(0/15 8-17 ? * MON-FRI *)", 40 * 30.4167 * 5 / 7),
        ("cron(0 0 1 * ? *)", 1),
        ("cron(0 0 L * ? *)", 1),
        ("cron(0 0 ? * 2#1 *)", 1),
        ("0 */6 * * *", 4 * 30.4167),
        ("30 3 * * 0", 30.4167 / 7),
        ("0 0 1 1,7 *", 2 / 12),
    ],
)
def test_schedules_as_runs_a_month(schedule: str, a_month: float) -> None:
    per_s = runs_per_second(schedule)
    assert per_s is not None
    assert per_s * SECONDS_PER_MONTH == pytest.approx(a_month, rel=1e-3)


@pytest.mark.parametrize("text", ["", "at(2026-12-25T00:00:00)", "rate(x)", "* *", "61 a * * *",
                                  "*/0 * * * *", "x" * 5000])  # fmt: skip
def test_a_schedule_that_cannot_be_read_is_not_guessed(text: str) -> None:
    assert runs_per_second(text) is None
