"""What a played load says of the scaling of each part, and what a stack says at rest."""

from __future__ import annotations

from decimal import Decimal
from functools import cache
from pathlib import Path
from typing import Any

import pytest
from support.realism import catalog, official_prices
from timeline.test_dispatch_formats import TERRAFORM
from timeline.test_scaling_over_time import GROUP, HOUR, played

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.load.definitions import compile_definitions
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.scenario.evaluator import Evaluation, Evaluator
from stackweight.scenario.model import Scenario
from stackweight.timeline.result import Timeline
from stackweight.timeline.scaled import _stepped, _turns
from stackweight.timeline.scales import PHASE, ScaleTrack

SHOP = Path(__file__).parent.parent / "fixtures" / "systems" / "scaling_shop"
SEARCH = "kubernetes.kubernetes_deployment.shop/search"
NODES = "aws_eks_node_group.general"


@cache
def shop() -> Evaluation:
    """Play the day of the shop in which every kind of thing scales."""
    evaluator = Evaluator(catalog(), official_prices(), LibraryBenchmarks.load_builtin())
    definitions = compile_definitions((SHOP / "load.yaml").read_text(encoding="utf-8"))
    stack = parse_stack(SHOP, ParseOptions())
    return evaluator.evaluate(stack, Scenario(name="day"), definitions, with_sweep=False)


def track(timeline: Timeline | None, address: str) -> ScaleTrack:
    assert timeline is not None
    return next(t for t in timeline.scaling if t.address.startswith(address))


def phase(found: ScaleTrack, second: float) -> dict[str, float | None]:
    """Return the counts of a moment by name."""
    row = [p for p in found.phases if p[0] <= second + 1e-6][-1]
    return dict(zip(PHASE, row, strict=True))


def test_a_new_instance_is_seen_starting_until_it_serves() -> None:
    api = track(shop().timeline, "aws_autoscaling_group.api")
    opening = next(e for e in api.events if e.reason == "plan" and e.after == 4)
    assert opening.at_s == 7 * HOUR
    assert opening.text == "by the clock (opening)"
    during, later = phase(api, opening.at_s), phase(api, (opening.done_s or 0) + 60)
    assert (during["ready"], during["starting"], during["low"]) == (2, 2, 4)
    assert (later["ready"], later["starting"]) == (4, 0)


def test_an_instance_that_leaves_is_seen_draining() -> None:
    api = track(shop().timeline, "aws_autoscaling_group.api")
    fewer = next(e for e in api.events if e.after == e.before - 1 and e.reason == "rule")
    during = phase(api, fewer.at_s)
    assert during["draining"] == 1  # it keeps its requests for deregistration_delay
    assert fewer.done_s == pytest.approx(fewer.at_s + 120, abs=60)
    assert "under 55%" in fewer.text


def test_the_most_instances_are_told_at_the_event_that_reaches_them() -> None:
    api = track(shop().timeline, "aws_autoscaling_group.api")
    told = [e for e in api.events if e.at_most]
    assert told
    assert told == [e for e in api.events if e.after == 8 > e.before]


def test_a_change_says_what_it_adds_to_an_hour() -> None:
    api = track(shop().timeline, "aws_autoscaling_group.api")
    # m5.large in Virginia: $0.096 an hour, and a gp3 root volume of 8 GB at $0.08 a GB a month.
    each = Decimal("0.096") + Decimal("0.08") * 8 / 730
    assert float(api.usd_per_hour or 0) == pytest.approx(float(each), rel=1e-4)
    for event in api.events:
        assert float(event.usd_per_hour or 0) == pytest.approx(
            float(each) * (event.after - event.before), rel=1e-4
        )


def test_pods_wait_for_the_node_that_starts_for_them() -> None:
    timeline = shop().timeline
    pods, nodes = track(timeline, SEARCH), track(timeline, NODES)
    waits = [p for p in pods.phases if p[PHASE.index("waiting")] > 0]
    assert waits
    begun = next(e for e in nodes.events if e.reason == "room")
    assert phase(pods, begun.at_s)["waiting"] == 1
    assert phase(nodes, begun.at_s)["starting"] == 1
    assert (pods.unit, nodes.unit) == ("pods", "nodes")
    assert pods.usd_per_hour is None
    assert nodes.usd_per_hour is not None


def test_what_follows_the_load_by_itself_is_told_as_a_rise_and_a_fall() -> None:
    timeline = shop().timeline
    for address in ("aws_lambda_function.receipts", "aws_rds_cluster.orders"):
        events = track(timeline, address).events
        assert 2 <= len(events) <= 3
        assert max(events, key=lambda e: e.after).after > events[0].after
    assert track(timeline, "aws_dynamodb_table.sessions").unit == "read units"


def test_a_day_stays_small() -> None:
    timeline = shop().timeline
    assert timeline is not None
    assert max(len(t.phases) for t in timeline.scaling) <= 120
    assert sum(len(t.model_dump_json()) for t in timeline.scaling) < 40_000


def test_every_part_that_scales_says_so_at_rest() -> None:
    found = {(s.address, s.unit): s for s in shop().scaling}
    assert [k for k in found if k[0].startswith("aws_rds")] == [("aws_rds_cluster.orders", "ACUs")]
    api = found["aws_autoscaling_group.api", "instances"]
    assert (api.now, api.low, api.high) == (2, 2, 8)
    assert [t.kind for t in api.triggers] == ["rule", "plan", "plan"]
    assert api.triggers[0].text == "CPU over 55%"
    nodes = found[NODES, "nodes"]
    assert (nodes.low, nodes.high, nodes.triggers[0].text) == (2, 12, "pods without a place")
    assert found[SEARCH, "pods"].runs_on == [NODES]
    assert found["aws_lambda_function.receipts", "environments"].high == 60
    table = found["aws_dynamodb_table.sessions", "read units"]
    assert table.triggers[0].text == "throughput in use over 70%"


def test_an_old_result_without_scaling_still_opens() -> None:
    timeline = shop().timeline
    assert timeline is not None
    old = timeline.model_dump(mode="json")
    del old["scaling"], old["cost"]["per_instance_hour"]
    assert Timeline.model_validate(old).scaling == []


@pytest.mark.parametrize(
    ("event", "reasons", "after"),
    [
        ({"at": "2h", "lasts": "1h", "capacity": 0.5}, ["failure", "back"], 2.0),
        ({"at": "2h", "lasts": "1h", "interrupt": 0.5}, ["interrupt"], 3.0),
    ],
)
def test_what_takes_instances_away_is_told(
    evaluate: Any, event: dict[str, Any], reasons: list[str], after: float
) -> None:
    profile = {
        "kind": "steady", "duration": "6h", "step": "1m", "events": [{"target": GROUP, **event}],
    }  # fmt: skip
    timeline = played(evaluate, {"min": 4, "max": 9, "metric": "cpu", "target": 90, "spot": 0.5},
                      profile)  # fmt: skip
    group = track(timeline, GROUP)
    assert [e.reason for e in group.events] == reasons
    first = group.events[0]
    assert (first.at_s, first.before, first.after) == (2 * HOUR, 4, after)
    now = phase(group, 2 * HOUR)
    assert now["ready"] == after
    assert (now["failed"], now["starting"]) == ((2, 0) if reasons[0] == "failure" else (0, 1))


ZONE = """
version: 1
drivers: {visits: {kind: rate, value: 20, every: second}}
actions:
  visit:
    rate: drivers.visits
    request:
      path: [aws_lb.front]
      at: aws_autoscaling_group.web
      steps: [{do: compute, time: 5ms}]
runtime:
  - target: aws_autoscaling_group.web
    vcpus: 2
    scaling: {min: 4, max: 6, metric: cpu, target: 60}
load_profile:
  kind: steady
  duration: 1h
  events: [{zone: a, at: 20m, lasts: 15m}]
"""


def test_a_lost_zone_is_over_when_others_have_taken_its_place(tmp_path: Path) -> None:
    (tmp_path / "main.tf").write_text(TERRAFORM)
    evaluator = Evaluator(catalog(), official_prices(), LibraryBenchmarks.load_builtin())
    stack = parse_stack(tmp_path, ParseOptions())
    timeline = evaluator.evaluate(
        stack, Scenario(name="zone"), compile_definitions(ZONE), with_sweep=False
    ).timeline
    group = track(timeline, "aws_autoscaling_group.web")
    lost, back = (e for e in group.events if e.reason in ("failure", "back"))
    assert (lost.before, lost.after, back.before, back.after) == (4, 2, 2, 4)
    assert back.text == "new instances in the other zones"
    assert 20 * 60 < back.at_s < 35 * 60, "before the zone works again"
    assert phase(group, back.at_s - 60)["failed"] == 2
    assert (phase(group, back.at_s)["ready"], phase(group, back.at_s)["failed"]) == (4, 0)
    assert timeline is not None
    serving = dict(zip(timeline.times_s, timeline.pools[0].serving, strict=True))
    assert min(n for at, n in serving.items() if at >= back.at_s + timeline.profile.step_s) == 4


def test_small_ripples_are_no_change() -> None:
    assert _turns([10, 10, 11, 10, 11, 10]) == []
    assert _turns([1, 1, 5, 9, 8, 9, 3, 3]) == [(1, 3), (3, 6)]
    assert _turns([9, 8, 7, 2, 2, 2, 9]) == [(0, 3), (5, 6)]


def test_counts_in_small_steps_are_rounded_up() -> None:
    assert _stepped([0.6, 1.1, 2.0], 0.5) == [1.0, 1.5, 2.0]
    assert max(_stepped([399.0, 400.0], 1.0)) == 400
