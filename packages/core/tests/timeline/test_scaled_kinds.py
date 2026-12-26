"""The less usual kinds that scale, each with the same signs at rest and through a day.

Machines that a capacity provider starts for tasks, functions that are kept ready, Jobs for
messages, an app plan, units of throughput and database nodes.
"""

from __future__ import annotations

from functools import cache
from itertools import pairwise
from pathlib import Path

import pytest
from support.realism import catalog, official_prices

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.load.definitions import compile_definitions
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.scenario.evaluator import Evaluation, Evaluator
from stackweight.scenario.model import Scenario
from stackweight.timeline.finer import _busiest
from stackweight.timeline.scales import PHASE, PREPARED, Scales, ScaleTrack
from stackweight.timeline.stands import Stand

SHOP = Path(__file__).parent.parent / "fixtures" / "systems" / "scaling_kinds"
HOSTS = "aws_autoscaling_group.hosts"
WEB = "aws_ecs_service.web"
PRICES = "aws_lambda_function.prices"
JOBS = "kubernetes.kubernetes_scaled_job.shop/reports"
SITE, PLAN = "azurerm_linux_web_app.site", "azurerm_service_plan.site"
CARTS = "azurerm_cosmosdb_sql_container.carts"
CLICKS = "azurerm_eventhub_namespace.clicks"
STOCK = "google_spanner_instance.stock"
EVERY = [
    (HOSTS, "instances"), (WEB, "tasks"), (PRICES, "environments"), (PRICES, PREPARED),
    (CARTS, "RU/s"), (CLICKS, "throughput units"), (SITE, "instances"), (STOCK, "nodes"),
    (JOBS, "Jobs"),
]  # fmt: skip


@cache
def shop() -> Evaluation:
    evaluator = Evaluator(catalog(), official_prices(), LibraryBenchmarks.load_builtin())
    definitions = compile_definitions((SHOP / "load.yaml").read_text(encoding="utf-8"))
    stack = parse_stack(SHOP, ParseOptions())
    return evaluator.evaluate(stack, Scenario(name="day"), definitions, with_sweep=False)


def rest(address: str, unit: str) -> Scales:
    return next(s for s in shop().scaling if (s.address, s.unit) == (address, unit))


def track(address: str, unit: str) -> ScaleTrack:
    timeline = shop().timeline
    assert timeline is not None
    return next(t for t in timeline.scaling if (t.address, t.unit) == (address, unit))


def column(found: ScaleTrack, name: str) -> list[float]:
    return [p[PHASE.index(name)] or 0.0 for p in found.phases]


@pytest.mark.parametrize(("address", "unit"), EVERY)
def test_every_kind_is_told_at_rest_and_through_the_day(address: str, unit: str) -> None:
    before, during = rest(address, unit), track(address, unit)
    assert before.triggers
    assert column(during, "low")[0] == before.low
    assert column(during, "high")[0] == before.high
    ready = column(during, "ready")
    assert before.low <= min(ready) < max(ready) <= (before.high or 0) or unit in (
        "throughput units",  # it never takes one away, so every day but the first is the same
    )
    assert during.events or unit == "throughput units"
    times = column(during, "at_s")
    assert all(a < b for a, b in pairwise(times))


def test_machines_start_for_the_tasks_that_wait() -> None:
    tasks, machines = track(WEB, "tasks"), track(HOSTS, "instances")
    assert max(column(tasks, "waiting")) >= 1
    assert max(column(machines, "starting")) >= 1
    more = next(e for e in machines.events if e.after > e.before)
    assert (more.reason, more.text) == ("room", "tasks had no place")
    assert more.done_s is not None
    assert more.done_s > more.at_s
    assert float(more.usd_per_hour or 0) == pytest.approx(0.0969, abs=0.001)
    fewer = next(e for e in machines.events if e.after < e.before)
    assert fewer.text == "instance not needed for a while"
    assert rest(HOSTS, "instances").by == "capacity provider"


def test_what_a_function_keeps_ready_is_apart_from_what_it_runs() -> None:
    kept = track(PRICES, PREPARED)
    more = next(e for e in kept.events if e.after > e.before)
    assert more.text.startswith("prepared environments in use")
    assert more.text.endswith("over 70%")
    assert rest(PRICES, PREPARED).triggers[0].text == "prepared environments in use over 70%"
    assert max(column(kept, "starting")) >= 1


def test_jobs_come_in_whole_numbers() -> None:
    jobs = track(JOBS, "Jobs")
    counts = [*column(jobs, "ready"), *column(jobs, "starting"), *column(jobs, "waiting")]
    assert all(n == round(n) for n in counts)
    assert len(jobs.events) <= 6, "not a change for every look at the queue"
    assert jobs.events[0].text == rest(JOBS, "Jobs").triggers[0].text == "a Job for each message"


def test_an_app_and_its_plan_show_the_same_instances() -> None:
    assert track(SITE, "instances").members == [SITE, PLAN]
    app, plan = rest(SITE, "instances"), rest(PLAN, "instances")
    assert (app.low, app.high, app.now) == (plan.low, plan.high, plan.now) == (1, 6, 1)


def test_a_container_of_data_pays_for_a_tenth_at_the_least() -> None:
    assert (rest(CARTS, "RU/s").low, rest(CARTS, "RU/s").high) == (400, 4000)
    assert min(column(track(CARTS, "RU/s"), "ready")) >= 400


def test_a_long_step_shows_the_moment_in_which_most_was_under_way() -> None:
    calm, busy, after = Stand(1, 9, 2), Stand(1, 9, 2, starting=3), Stand(1, 9, 5)
    assert _busiest([calm, busy, after]) == busy
    assert _busiest([calm, after]) == after
