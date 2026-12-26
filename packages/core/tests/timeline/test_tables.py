"""How the provisioned throughput of a table follows its load, against what AWS documents."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from support.scaling_cases import links_of

from stackweight.timeline.readers.aws import table_scaling
from stackweight.timeline.scaling import NEVER, Scaling
from stackweight.timeline.tables import Decreases, TableScaler

RULE = Scaling(
    "DynamoDB auto scaling", 100, 400_000, target=70, points_out=2, points_in=15,
    scale_in_ratio=50 / 70,
)  # fmt: skip
CODE = """
resource "aws_dynamodb_table" "t" {
  name           = "t"
  billing_mode   = "PROVISIONED"
  hash_key       = "id"
  read_capacity  = 100
  write_capacity = 5
}
resource "aws_appautoscaling_target" "read" {
  min_capacity       = 100
  max_capacity       = 1000
  resource_id        = "table/t"
  scalable_dimension = "dynamodb:table:ReadCapacityUnits"
  service_namespace  = "dynamodb"
}
"""
POLICY = """
resource "aws_appautoscaling_policy" "read" {
  name               = "read"
  policy_type        = "TargetTrackingScaling"
  resource_id        = aws_appautoscaling_target.read.resource_id
  scalable_dimension = aws_appautoscaling_target.read.scalable_dimension
  service_namespace  = aws_appautoscaling_target.read.service_namespace
  target_tracking_scaling_policy_configuration {
    target_value       = 70
    scale_in_cooldown  = 1800
    scale_out_cooldown = 60
    %s
  }
}
"""
SCHEDULE = """
resource "aws_appautoscaling_scheduled_action" "morning" {
  name               = "morning"
  resource_id        = aws_appautoscaling_target.read.resource_id
  scalable_dimension = aws_appautoscaling_target.read.scalable_dimension
  service_namespace  = aws_appautoscaling_target.read.service_namespace
  schedule           = "cron(0 8 * * ? *)"
  scalable_target_action {
    min_capacity = 500
    max_capacity = 1000
  }
}
"""


def _run(table: TableScaler, minutes: int, consumed: Callable[[int], float]) -> list[float]:
    """Return the capacity in each minute; no more is consumed than there is, bursts left out."""
    out = []
    for n in range(minutes):
        table.arrive(n * 60.0, 60.0)
        out.append(table.ready)
        used = min(consumed(n), table.ready)
        table.observe((n + 1) * 60.0, 60.0, used / table.ready * 100)
    return out


def _table(ready: float, left: float = 4) -> TableScaler:
    return TableScaler(RULE, 180.0, ready, whole=False, decreases=Decreases(left))


def test_what_is_refused_does_not_count_as_use() -> None:
    """A full table shows 100%, however much more is asked for: 10 / 7 of it at a time."""
    found = _run(_table(100), 30, lambda _: 10_000)
    sizes = list(dict.fromkeys(found))
    assert sizes[:5] == [100, 143, 205, 293, 419]


def test_a_smaller_table_takes_as_long_as_a_larger_one() -> None:
    found = _run(_table(1000), 30, lambda _: 300)
    # Fifteen minutes under 50%, and three for the change.
    assert found[:18] == [1000] * 18
    assert found[18:] == [429] * 12


@pytest.mark.parametrize(("used", "after"), [(510, 1000), (490, 700)])
def test_units_go_when_the_use_is_20_points_under_the_target(used: float, after: float) -> None:
    assert _run(_table(1000), 40, lambda _: used)[-1] == after


def test_a_table_is_made_smaller_four_times_and_then_once_an_hour() -> None:
    """The load falls by two fifths of itself every quarter of an hour."""
    table = _table(200_000)
    _run(table, 360, lambda n: 100_000 * 0.6 ** (n // 15))
    down = [c.at for c in table.changes]
    assert len(down) == 8
    assert all(n <= 4 + at / 3600 for n, at in enumerate(down, 1))


def test_reads_and_writes_share_the_decreases() -> None:
    shared = Decreases(1)
    reads, writes = (
        TableScaler(RULE, 180.0, 1000, whole=False, decreases=shared) for _ in range(2)
    )
    _run(reads, 20, lambda _: 300)
    assert _run(writes, 20, lambda _: 300)[-1] == 1000


def test_the_waits_of_the_policy_count(tmp_path: Path) -> None:
    links = links_of(tmp_path, {"terraform": CODE + POLICY % ""})
    rule = table_scaling("aws_dynamodb_table.t", links, "ReadCapacityUnits")
    assert rule is not None
    assert (rule.cooldown_out, rule.cooldown_in, rule.last_counts) == (60, 1800, True)
    assert rule.scale_in_ratio == pytest.approx(50 / 70)
    links = links_of(tmp_path, {"terraform": CODE + POLICY % "disable_scale_in = true"})
    rule = table_scaling("aws_dynamodb_table.t", links, "ReadCapacityUnits")
    assert rule is not None
    assert rule.points_in == NEVER


def test_a_schedule_needs_no_policy(tmp_path: Path) -> None:
    links = links_of(tmp_path, {"terraform": CODE + SCHEDULE})
    rule = table_scaling("aws_dynamodb_table.t", links, "ReadCapacityUnits")
    assert rule is not None
    assert [p.min for p in rule.plans] == [500]
    assert rule.target is None
