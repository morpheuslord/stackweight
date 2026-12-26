"""Matrix 4: when things go wrong.

The small AWS system of matrix 3 (two servers of 2 vCPU, 10 ms of work a request, so full at 400
requests a second) meets overloads, retries, outages, used-up credits, full pools and late
scaling, and the tool meets broken definitions, broken code and missing prices. What must come
out is worked out by hand here, or is the message a person needs.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Mapping
from decimal import Decimal
from pathlib import Path
from typing import Any, Final

import pytest
import yaml
from support import small_systems as small
from support.full_matrix import WEEKLY
from support.matrix_checks import evaluate, holds, price_source, read, waits_of_two

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.catalog import Catalog
from stackweight.graph.build import build_graph
from stackweight.load.definitions import compile_definitions
from stackweight.load.drivers import LoadInputs
from stackweight.load.engine import LoadEngine
from stackweight.load.schema import DefinitionError
from stackweight.load.trace import TraceStore
from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.errors import StackNotFound
from stackweight.scenario.evaluator import Evaluation, Evaluator
from stackweight.timeline.result import ActionSeries, Timeline

FULL: Final = 400
WAITS: Final = 5 + 3 + 2
"""Milliseconds each request waits for the bucket, the database and the queue."""
MATLOAD: Final = "load model (timeline/)"
"""Marks what the load model has to fix; see the matrix in the project files."""

type Edit = Callable[[dict[str, Any]], None]


@pytest.fixture(scope="module")
def system(tmp_path_factory: pytest.TempPathFactory) -> ParsedStack:
    return read(small.system(tmp_path_factory.mktemp("aws"), "aws", "terraform"))


def _text(rate: float, edit: Edit | None = None, **sections: Any) -> str:
    document = yaml.safe_load(small.load_text("aws", rate))
    document.update(sections)
    if edit is not None:
        edit(document)
    return str(yaml.safe_dump(document, sort_keys=False))


def _steady(minutes: int = 20, **more: Any) -> dict[str, Any]:
    return {"kind": "steady", "duration": f"{minutes}m", **more}


def _played(found: Evaluation) -> tuple[Timeline, ActionSeries]:
    assert found.timeline is not None
    return found.timeline, found.timeline.actions[0]


def _failed(timeline: Timeline) -> float:
    return timeline.summary.failed / timeline.summary.requests


def _at(timeline: Timeline, values: list[float], minute: float) -> float:
    pairs = zip(timeline.times_s, values, strict=True)
    return min(pairs, key=lambda pair: abs(pair[0] - minute * 60))[1]


# -- retries and timeouts ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "retries", [0, pytest.param(1, marks=WEEKLY), 2, pytest.param(5, marks=WEEKLY)]
)
@pytest.mark.parametrize("over", [1.2, 1.5, pytest.param(3.0, marks=WEEKLY)])
def test_retries_add_attempts_and_save_nothing(
    system: ParsedStack, over: float, retries: int
) -> None:
    """Every attempt fails with the same chance p, and what is answered is what fits.

    So ``rate x (1 - p^(retries + 1)) = full``: the share that fails for good does not depend on
    the retries, and the servers see ``(1 - p^(retries + 1)) / (1 - p)`` attempts a request.
    """
    clients = {"retries": retries, "backoff": "1s", "timeout": "5s"}

    def full_queue(document: dict[str, Any]) -> None:
        document["runtime"][0]["queue_limit"] = 50

    text = _text(over * FULL, full_queue, clients=clients, load_profile=_steady())
    timeline, series = _played(evaluate(system, text))
    lost = 1 - 1 / over
    each = lost ** (1 / (retries + 1))
    assert _failed(timeline) == pytest.approx(lost, abs=0.02)
    attempts = _at(timeline, series.attempts_per_s, 15) / (over * FULL)
    assert attempts == pytest.approx((1 - lost) / (1 - each), rel=0.05)
    assert not timeline.summary.holds


def test_a_long_timeout_costs_nothing(system: ParsedStack) -> None:
    text = _text(200, clients={"timeout": "30s", "retries": 3}, load_profile=_steady())
    timeline, series = _played(evaluate(system, text))
    assert _failed(timeline) == 0
    assert _at(timeline, series.attempts_per_s, 10) == pytest.approx(200)
    assert timeline.summary.holds


def test_a_slow_outside_service_with_a_timeout(system: ParsedStack) -> None:
    """The bucket needs 5 s instead of 5 ms for 5 of 20 minutes, and callers wait one second."""
    event = {"target": {"type": "aws_s3_bucket"}, "at": "5m", "lasts": "5m", "slower": 1000}
    text = _text(200, clients={"timeout": "1s"}, load_profile=_steady(events=[event]))
    timeline, series = _played(evaluate(system, text))
    assert _failed(timeline) == pytest.approx(0.25, abs=0.01)
    assert _at(timeline, series.error_rate, 7.5) > 0.98
    assert _at(timeline, series.error_rate, 12) == 0


# -- events --------------------------------------------------------------------------------------


def test_half_the_servers_gone_and_enough_left(system: ParsedStack) -> None:
    """160 a second on half the servers is 80% of what is left: slower, and nothing fails."""
    event = {"target": {"type": "aws_instance"}, "at": "10m", "lasts": "10m", "capacity": 0.5}
    timeline, series = _played(
        evaluate(system, _text(160, load_profile=_steady(40, events=[event])))
    )
    assert _failed(timeline) == 0
    assert _at(timeline, series.mean_ms, 5) == pytest.approx(
        waits_of_two(10, 0.4) + WAITS, rel=0.02
    )
    assert _at(timeline, series.mean_ms, 15) == pytest.approx(
        waits_of_two(10, 0.8) + WAITS, rel=0.05
    )


def test_half_the_servers_gone_and_too_few_left(system: ParsedStack) -> None:
    """240 a second on 200 for 10 minutes: 40 a second queue up, 12,000 after 5 minutes.

    A queue of 12,000 takes 60 s, as long as callers wait. From then on what arrives too much
    fails: 40 a second for 5 minutes, and at most the queue there is at the end.
    """
    event = {"target": {"type": "aws_instance"}, "at": "10m", "lasts": "10m", "capacity": 0.5}
    timeline, series = _played(
        evaluate(system, _text(240, load_profile=_steady(40, events=[event])))
    )
    assert 0.9 * 40 * 300 <= timeline.summary.failed <= 40 * 300 + 12_000
    assert _at(timeline, series.error_rate, 5) == 0
    assert _at(timeline, series.error_rate, 35) == 0


@pytest.mark.xfail(strict=True, reason=f"{MATLOAD}: the share needed ignores what is gone")
def test_the_message_says_how_much_is_needed_of_what_is_left(system: ParsedStack) -> None:
    event = {"target": {"type": "aws_instance"}, "at": "10m", "lasts": "10m", "capacity": 0.5}
    timeline, _ = _played(evaluate(system, _text(240, load_profile=_steady(40, events=[event]))))
    (finding,) = [f for f in timeline.findings if f.kind == "overloaded"]
    assert finding.worst == pytest.approx(1.2, abs=0.02)


def _gone(kind: str) -> dict[str, Any]:
    return {"target": {"type": kind}, "at": "5m", "lasts": "5m", "capacity": 0}


@pytest.mark.parametrize(
    "kind",
    [
        "aws_instance",
        pytest.param(
            "aws_db_instance",
            marks=pytest.mark.xfail(
                strict=True, reason=f"{MATLOAD}: an event on what has no known limit does nothing"
            ),
        ),
        "aws_s3_bucket",
        pytest.param(
            "aws_sqs_queue",
            marks=pytest.mark.xfail(
                strict=True, reason=f"{MATLOAD}: an event on what has no known limit does nothing"
            ),
        ),
    ],
)
def test_nothing_is_answered_while_a_part_is_gone(system: ParsedStack, kind: str) -> None:
    """A restart, a zone or a whole service gone for 5 of 20 minutes: a quarter fails."""
    text = _text(200, clients={"timeout": "2s"}, load_profile=_steady(events=[_gone(kind)]))
    timeline, series = _played(evaluate(system, text))
    assert _at(timeline, series.error_rate, 7.5) > 0.95
    assert _failed(timeline) == pytest.approx(0.25, abs=0.02)
    assert not timeline.summary.holds


def test_a_service_ten_times_slower(system: ParsedStack) -> None:
    event = {"target": {"type": "aws_s3_bucket"}, "at": "5m", "lasts": "5m", "slower": 10}
    timeline, series = _played(evaluate(system, _text(200, load_profile=_steady(events=[event]))))
    usual = waits_of_two(10, 0.5) + WAITS
    assert _at(timeline, series.mean_ms, 2) == pytest.approx(usual, rel=0.01)
    assert _at(timeline, series.mean_ms, 7.5) == pytest.approx(usual + 9 * 5, rel=0.01)
    assert _at(timeline, series.mean_ms, 15) == pytest.approx(usual, rel=0.01)


@pytest.mark.parametrize(
    ("target", "at", "message"),
    [
        ("aws_instance.gone", "5m", "aws_instance.gone matches no resource in this scan"),
        ("aws_instance.web", "50m", None),
    ],
    ids=["on-nothing", "after-the-end"],
)
def test_an_event_that_changes_nothing(
    system: ParsedStack, target: str, at: str, message: str | None
) -> None:
    event = {"target": target, "at": at, "lasts": "5m", "capacity": 0}
    found = evaluate(system, _text(200, load_profile=_steady(events=[event])))
    timeline, _ = _played(found)
    assert _failed(timeline) == 0
    assert found.load is not None
    assert [d.message for d in found.load.diagnostics] == ([message] if message else [])


# -- burst credits -------------------------------------------------------------------------------

STANDARD: Final = 'tags = { role = "web" }\n  credit_specification { cpu_credits = "standard" }'
_CREDIT: Final = Decimal("0.05")
"""Dollars a vCPU hour above the baseline costs, from the price list."""


def _burstable(root: Path, *, standard: bool = False) -> ParsedStack:
    """The system on t3.medium: 2 vCPU, of which 20% last for ever."""
    path = small.system(root, "aws", "terraform") / "main.tf"
    text = path.read_text(encoding="utf-8")
    text = text.replace('instance_type     = "m6i.large"', 'instance_type     = "t3.medium"')
    if standard:
        text = text.replace('tags              = { role = "web" }', STANDARD)
    path.write_text(text, encoding="utf-8")
    return read(root)


def _credits(found: Evaluation) -> Decimal:
    lines = [i for i in found.estimate.line_items if i.component_id == "cpu_credits"]
    assert lines
    assert all(i.priced for i in lines)
    return sum((i.monthly_usd or Decimal(0) for i in lines), Decimal(0))


@pytest.mark.parametrize(
    ("rate", "above"),
    [(40, "0"), (80, "0"), (200, "0.3"), (300, "0.55"), (800, "0.8")],
    ids=["10%", "at-baseline", "50%", "75%", "200%"],
)
def test_cpu_above_the_baseline_is_charged(tmp_path: Path, rate: float, above: str) -> None:
    """T3 bursts for a charge unless told not to: the share above 20%, of 2 x 2 vCPU."""
    found = evaluate(_burstable(tmp_path), _text(rate))
    expected = Decimal(above) * 4 * small.HOURS * _CREDIT
    assert float(_credits(found)) == pytest.approx(float(expected), abs=0.01)


def test_a_quiet_night_pays_for_a_busy_evening(tmp_path: Path) -> None:
    """One credit is a vCPU minute: what 24 hours earn counts, so the daily average decides."""
    profile = [0.2] * 12 + [1.8] * 12
    found = evaluate(_burstable(tmp_path), _text(80, time_profile=profile))
    assert _credits(found) == pytest.approx(Decimal(0), abs=Decimal("0.01"))


def test_the_month_and_the_day_charge_the_same_credits(tmp_path: Path) -> None:
    text = _text(200, load_profile={"kind": "steady", "duration": "24h"})
    found = evaluate(_burstable(tmp_path), text)
    timeline, _ = _played(found)
    assert timeline.cost is not None
    assert timeline.cost.usd_per_month is not None
    assert float(timeline.cost.usd_per_month) == pytest.approx(
        float(found.estimate.totals.total_usd), rel=0.001
    )


def test_a_group_of_burstable_machines_pays_too(tmp_path: Path) -> None:
    text = _text(200).replace("type: aws_instance", "type: aws_autoscaling_group")
    found = evaluate(read(small.write(tmp_path, {"main.tf": _group("t3.medium", 2, 2)})), text)
    assert float(_credits(found)) == pytest.approx(0.3 * 4 * 730 * 0.05, abs=0.01)


def test_standard_credits_run_out(tmp_path: Path) -> None:
    """Without a charge 20% is what lasts: 80 a second of 200, and it is full at 0.4 times."""
    text = _text(200, load_profile={"kind": "steady", "duration": "24h"})
    found = evaluate(_burstable(tmp_path, standard=True), text)
    timeline, _ = _played(found)
    assert holds(found)[2] == pytest.approx(0.4, rel=0.01)
    assert _failed(timeline) == pytest.approx(0.6, abs=0.01)
    assert not [i for i in found.estimate.line_items if i.component_id == "cpu_credits"]


def test_saved_credits_last_as_long_as_they_should(tmp_path: Path) -> None:
    """At 5% a machine fills up its 576 credits. At 80% it uses 96 an hour and earns 24.

    576 credits then last 8 hours.
    """
    spike = {"kind": "spike", "to": 16, "at": "2h", "rise": "1m", "hold": "14h", "fall": "1m"}
    text = _text(20, load_profile={**spike, "duration": "24h"})
    timeline, _ = _played(evaluate(_burstable(tmp_path, standard=True), text))
    gone = [f for f in timeline.findings if f.kind == "credits_gone"]
    assert gone
    assert gone[0].at_s / 3600 == pytest.approx(10, abs=0.3)


def test_a_small_disk_uses_up_its_burst(tmp_path: Path) -> None:
    """20 GB of gp2 lasts at 100 operations a second and may do 3,000 for 5.4 million credits.

    500 a second on each server use 400 a second more than it earns: 13,500 s.
    """
    path = small.system(tmp_path, "aws", "terraform") / "main.tf"
    text = path.read_text(encoding="utf-8").replace('volume_type = "gp3"', 'volume_type = "gp2"')
    path.write_text(text, encoding="utf-8")

    def disk(document: dict[str, Any]) -> None:
        document["actions"]["view"]["ops"] = {"disk_io": 100}
        servers = {"type": "aws_instance", "tags": {"role": "web"}}
        document["relations"] = [{"op": "disk_io", "to": servers}]

    spike = {"kind": "ramp", "begin": 0, "to": 1, "at": "1m", "rise": "1s", "duration": "12h"}
    found = evaluate(read(tmp_path), _text(10, disk, load_profile=spike))
    timeline, _ = _played(found)
    gone = [f for f in timeline.findings if f.kind == "credits_gone"]
    assert gone
    assert gone[0].at_s == pytest.approx(60 + 13_500, rel=0.03)


# -- full pools ----------------------------------------------------------------------------------


def _pool(size: int, wait_ms: float) -> Edit:
    def edit(document: dict[str, Any]) -> None:
        to = {"to": {"type": "aws_db_instance"}, "per_instance": size}
        document["runtime"][0]["connections"] = [to]
        document["actions"]["view"]["request"]["steps"][2]["wait"] = f"{wait_ms}ms"

    return edit


@pytest.mark.parametrize(
    ("size", "wait_ms"), [(1, 20), (2, 50), (5, 100), (10, 400)], ids="{}".format
)
def test_a_pool_is_the_first_limit(system: ParsedStack, size: int, wait_ms: float) -> None:
    """A pool of n answers ``n / wait`` a second on each of the two servers."""
    most = 2 * size / (wait_ms / 1000)
    found = evaluate(system, _text(most / 2, _pool(size, wait_ms)))
    first, limit, until = holds(found)
    assert first == "aws_instance.web"
    assert "connection" in limit
    assert until == pytest.approx(2.0, rel=0.02)


def test_a_pool_of_one_waits_as_the_textbook_says(system: ParsedStack) -> None:
    """One connection, 10 ms each with half that spread, 75 a second: Pollaczek and Khinchine."""
    found = evaluate(system, _text(150, _pool(1, 10)))
    assert found.load is not None
    use = 0.75
    query = 10 + use / (1 - use) * 10 * (1 + 0.5**2) / 2
    expected = waits_of_two(10, 150 / FULL) + 5 + 2 + query
    assert found.load.latency[0].mean_ms == pytest.approx(expected, rel=0.02)


def test_a_full_pool_fails_what_is_too_much(system: ParsedStack) -> None:
    """Two pools of one, 20 ms each, answer 100 of 150 a second."""
    text = _text(150, _pool(1, 20), clients={"timeout": "2s"}, load_profile=_steady())
    timeline, _ = _played(evaluate(system, text))
    assert _failed(timeline) == pytest.approx(1 / 3, abs=0.03)


# -- scaling that comes late, or not at all ------------------------------------------------------


def _group(size: str, least: int, most: int) -> str:
    return f"""
    provider "aws" {{ region = "ap-south-1" }}
    resource "aws_launch_template" "web" {{ instance_type = "{size}" }}
    resource "aws_autoscaling_group" "web" {{
      min_size         = {least}
      desired_capacity = {least}
      max_size         = {most}
      launch_template {{ id = aws_launch_template.web.id }}
      tag {{
        key                 = "role"
        value               = "web"
        propagate_at_launch = true
      }}
    }}
    resource "aws_autoscaling_policy" "cpu" {{
      name                   = "cpu"
      autoscaling_group_name = aws_autoscaling_group.web.name
      policy_type            = "TargetTrackingScaling"
      target_tracking_configuration {{
        predefined_metric_specification {{ predefined_metric_type = "ASGAverageCPUUtilization" }}
        target_value = 50
      }}
    }}
    resource "aws_s3_bucket" "media" {{ bucket = "shop-media" }}
    resource "aws_sqs_queue" "jobs" {{ name = "shop-jobs" }}
    resource "aws_db_instance" "main" {{
      engine            = "postgres"
      instance_class    = "db.m6i.large"
      storage_type      = "gp3"
      allocated_storage = 100
    }}
    """


@pytest.mark.parametrize(
    ("most", "serving"), [(20, 8), (6, 6), (2, 2)], ids=["room", "too-few", "no-scaling"]
)
def test_a_spike_and_a_group(tmp_path: Path, most: int, serving: int) -> None:
    """Four times the load of two full-to-a-half servers needs eight at the target of 50%.

    Fewer than four cannot answer it at all, and one more than the rule needs is not started.
    """
    text = _text(200).replace("type: aws_instance", "type: aws_autoscaling_group")
    document = yaml.safe_load(text)
    document["load_profile"] = {
        **{"kind": "ramp", "to": 4, "at": "5m", "rise": "1m", "duration": "3h"},
    }
    stack = read(small.write(tmp_path, {"main.tf": _group("m6i.large", 2, most)}))
    timeline, series = _played(evaluate(stack, yaml.safe_dump(document)))
    pools = [p for p in timeline.pools if p.address == "aws_autoscaling_group.web"]
    assert all(max(p.serving) <= most for p in pools)
    if most == 2:  # nothing changes, so there is no series of it
        assert _at(timeline, series.error_rate, 150) == pytest.approx(0.5, abs=0.02)
    else:
        assert serving <= _at(timeline, pools[0].serving, 150) <= min(serving * 1.25, most)
        assert _at(timeline, series.error_rate, 150) == 0
        assert max(series.error_rate) > 0.2  # until the first new machine serves
    assert timeline.summary.holds is False


# -- load definitions that are broken ------------------------------------------------------------


def _bad(change: Edit) -> str:
    return _text(200, change)


def _rate(value: object) -> str:
    return _bad(lambda d: d["drivers"]["rate"].update(value=value))


def _circle(document: dict[str, Any]) -> None:
    document["actions"]["view"]["request"]["steps"][-1]["then"] = [{"action": "view"}]


def _work_time(value: str) -> str:
    return _bad(lambda d: d["actions"]["view"]["request"]["steps"][0].update(time=value))


_BOMB: Final = "version: 1\na: &a [1,1,1,1,1,1,1,1,1]\n" + "".join(
    f"{c}: &{c} [{','.join([f'*{p}'] * 9)}]\n" for p, c in zip("abcdefgh", "bcdefghi", strict=True)
)

BROKEN: Final[Mapping[str, tuple[str, str]]] = {
    "empty": ("", "a definition file is a mapping with version, drivers, actions"),
    "a-list": ("- a\n", "a definition file is a mapping"),
    "tab": ("version: 1\n\tdrivers: {}", "cannot start any token at line 2, column 1"),
    "unclosed": ("version: 1\ndrivers: {a: [", "at line 2, column 15"),
    "no-version": (_bad(lambda d: d.pop("version")), "version: required field is missing"),
    "version-2": (_bad(lambda d: d.update(version=2)), "version: Input should be 1"),
    "unknown-key": (_bad(lambda d: d.update(driverz={})), "driverz: unknown field"),
    "unknown-driver": (
        _bad(lambda d: d["actions"]["view"].update(rate="drivers.ratee")),
        "actions.view.rate: no driver named 'ratee'",
    ),
    "half-an-expression": (
        _bad(lambda d: d["actions"]["view"].update(rate="drivers.rate *")),
        "actions.view.rate: syntax error",
    ),
    "division-by-zero": (
        _bad(lambda d: d["actions"]["view"].update(rate="drivers.rate / 0")),
        "actions.view.rate: result inf is not a finite number",
    ),
    "not-a-number": (_rate(math.nan), "drivers.rate.value: must be a finite number"),
    "infinite": (_rate(math.inf), "drivers.rate.value: must be a finite number"),
    "negative": (_rate(-1), "drivers.rate.value: must be a finite number of zero or more"),
    "a-word": (_rate("many"), "drivers.rate.value: Input should be a valid number"),
    "a-switch": (_rate(True), "drivers.rate.value: give a number, got true"),
    "impossible-rate": (_rate(1e300), "1e+300 events a second is more than any system gets"),
    "circle": (_bad(_circle), "actions hand work around in a circle: view -> view"),
    "wrong-unit": (_work_time("10 parsecs"), "unknown duration unit 'parsecs'"),
    "negative-time": (_work_time("-10ms"), "steps[0].time: not a duration: '-10ms'"),
    "min-over-max": (
        _bad(lambda d: d["runtime"][0].update(scaling={"min": 5, "max": 2})),
        "runtime[0].scaling: 'min' is more than 'max'",
    ),
    "alias-bomb": (_BOMB, "alias references after expansion"),
    "too-deep": ("version: 1\ndrivers: " + "[" * 20_000, "nested more than 100 levels deep"),
}


@pytest.mark.parametrize("name", BROKEN)
def test_a_broken_definition_says_what_is_wrong(system: ParsedStack, name: str) -> None:
    text, message = BROKEN[name]
    with pytest.raises(DefinitionError) as caught:
        evaluate(system, text)
    assert message in str(caught.value)


def test_an_action_given_twice_is_said() -> None:
    text = small.load_text("aws", 200) + "drivers:\n  rate: {kind: count, value: 1}\n"
    (warning,) = compile_definitions(text).warnings
    assert warning.level == "warning"
    assert warning.path == "drivers"
    line = len(text.splitlines()) - 1
    assert warning.message == f"given twice; only the last one, on line {line}, counts"


# -- no load and too much of it ------------------------------------------------------------------


def test_eight_times_the_actions_take_eight_times_as_long(system: ParsedStack) -> None:
    """Imported traffic brings hundreds of actions, and each brings relations of its own."""
    engine = LoadEngine(Catalog.load_builtin(), LibraryBenchmarks.load_builtin(), price_source())
    graph = build_graph(system, Catalog.load_builtin())

    def routed(count: int) -> float:
        document = yaml.safe_load(small.load_text("aws", 1))
        view = document["actions"]["view"]
        document["actions"] = {f"view_{n}": view for n in range(count)}
        definitions = compile_definitions(yaml.safe_dump(document))
        times = []
        for _ in range(3):
            started = time.process_time()
            engine.route(graph, definitions, LoadInputs(), frozenset(), TraceStore())
            times.append(time.process_time() - started)
        return min(times)

    routed(10)
    small_one, large = routed(50), routed(400)
    assert large < 14 * small_one, large / small_one


def test_no_load_costs_what_is_there(system: ParsedStack) -> None:
    found = evaluate(system, _text(0), with_sweep=True)
    assert found.estimate.totals.total_usd == small.CLOUDS["aws"].at_rest


def test_a_request_a_year_costs_next_to_nothing(system: ParsedStack) -> None:
    found = evaluate(system, _text(1 / 31_536_000), with_sweep=True)
    more = found.estimate.totals.total_usd - small.CLOUDS["aws"].at_rest
    assert 0 <= more < Decimal("0.000001")


def test_a_trillion_requests_a_second(system: ParsedStack) -> None:
    """No crash, no hang, no time that means nothing: it says how many times over it is."""
    found = evaluate(system, _text(1e12, load_profile=_steady()), with_sweep=True)
    assert found.load is not None
    assert found.load.latency[0].mean_ms is None
    assert holds(found)[2] == pytest.approx(FULL / 1e12, rel=0.01)
    timeline, _ = _played(found)
    assert _failed(timeline) == pytest.approx(1.0, abs=1e-6)


# -- what is missing or cannot be read -----------------------------------------------------------


def test_without_prices_nothing_is_free(system: ParsedStack) -> None:
    engine = Evaluator(Catalog.load_builtin(), price_source([]), LibraryBenchmarks.load_builtin())
    found = evaluate(system, _text(200), engine=engine)
    assert found.estimate.totals.total_usd == 0
    assert found.estimate.line_items
    for item in found.estimate.line_items:
        assert not item.priced or item.quantity == 0, item
        assert item.monthly_usd is None or item.quantity == 0, item


def _edited(root: Path, old: str, new: str) -> ParsedStack:
    path = small.system(root, "aws", "terraform") / "main.tf"
    text = path.read_text(encoding="utf-8")
    assert old in text
    path.write_text(text.replace(old, new), encoding="utf-8")
    return read(root)


_SERVERS: Final = 2 * small.HOURS * Decimal("0.101")


def test_a_size_nobody_knows_has_no_price_and_no_limit(tmp_path: Path) -> None:
    stack = _edited(tmp_path, '"m6i.large"', '"m99.fantastic"')
    found = evaluate(stack, _text(200))
    lines = [i for i in found.estimate.line_items if i.component_id == "instance_hours"]
    unpriced = [i for i in lines if i.address.startswith("aws_instance")]
    assert [i.monthly_usd for i in unpriced] == [None, None]
    assert all("m99.fantastic" in (i.reason or "") for i in unpriced)
    assert found.load is not None
    assert not [u for u in found.load.limits if u.label == "CPU"]
    missing = {u.address: u.reason for u in found.load.utilisation if u.dimension == "cpu_ms_per_s"}
    assert set(missing) == {"aws_instance.web[0]", "aws_instance.web[1]"}
    assert all(missing.values())


def test_a_size_from_a_variable_without_a_value(tmp_path: Path) -> None:
    stack = _edited(tmp_path, 'instance_type     = "m6i.large"', "instance_type     = var.size")
    found = evaluate(stack)
    at_rest = small.CLOUDS["aws"].at_rest
    assert found.estimate.totals.total_usd == at_rest - _SERVERS
    reasons = [
        i.reason or "" for i in found.estimate.line_items if i.component_id == "instance_hours"
    ]
    assert sum("var.size" in reason or "size" in reason for reason in reasons) == 2


def test_a_provider_without_a_region(tmp_path: Path) -> None:
    stack = _edited(tmp_path, '{ region = "ap-south-1" }', "{}")
    found = evaluate(stack)
    unpriced = [i for i in found.estimate.line_items if i.component_id == "instance_hours"]
    assert unpriced
    assert all(i.monthly_usd is None for i in unpriced)
    assert all("region" in (i.reason or "") for i in unpriced)


def test_half_of_the_code_cannot_be_read(tmp_path: Path) -> None:
    """One broken file: the rest is priced, and the file and its line are named."""
    small.system(tmp_path, "aws", "terraform")
    broken = 'resource "aws_instance" "more" {\n  instance_type = \n}\n'
    (tmp_path / "broken.tf").write_text(broken, encoding="utf-8")
    stack = read(tmp_path)
    assert evaluate(stack).estimate.totals.total_usd == small.CLOUDS["aws"].at_rest
    (warning,) = stack.warnings
    assert warning.origin is not None
    assert (warning.origin.file, warning.origin.line) == ("broken.tf", 2)


def test_a_folder_without_code(tmp_path: Path) -> None:
    (tmp_path / "readme.txt").write_text("nothing", encoding="utf-8")
    with pytest.raises(StackNotFound, match="no infrastructure code found"):
        read(tmp_path)


def test_a_count_nobody_knows(tmp_path: Path) -> None:
    stack = _edited(tmp_path, "count             = 2", "count             = var.servers")
    found = evaluate(stack)
    # One placeholder stands for them and is counted as one, as the guide says.
    one = small.HOURS * Decimal("0.101") + 20 * Decimal("0.0912")
    assert found.estimate.totals.total_usd == small.CLOUDS["aws"].at_rest - one
    assert [u.attribute for u in stack.unknowns if u.fillable] == ["count"]


def test_a_request_that_starts_at_nothing(system: ParsedStack) -> None:
    """The address is gone from the code: it is said, and no bytes are billed for a guess."""
    text = _bad(lambda d: d["actions"]["view"]["request"].update(at="aws_instance.gone"))
    found = evaluate(system, text)
    assert found.load is not None
    messages = {d.message for d in found.load.diagnostics}
    assert "aws_instance.gone matches no resource in this scan" in messages
    items = found.estimate.line_items
    sent = [i for i in items if "egress" in i.component_id or "out" in i.component_id]
    assert not [i for i in sent if i.monthly_usd]
