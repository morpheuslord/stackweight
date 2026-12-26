"""Requests that wait for another action, and the steps that follow a miss."""

from __future__ import annotations

from typing import Any

import pytest
import yaml
from support.modelled import model_from
from support.shapes import document, machines_named

from stackweight.timeline.model import LoadModel
from stackweight.timeline.profiles import Curve
from stackweight.timeline.simulate import simulate
from stackweight.timeline.steady import ActionLatency, limits_at, steady_latency, steady_state

API, SVC = "aws_instance.api", "aws_instance.svc"


def cpu(ms: float, **more: Any) -> dict[str, Any]:
    return {"do": "compute", "time": f"{ms}ms", **more}


def model(actions: dict[str, Any], *, door: int | None = None, room: int = 400) -> LoadModel:
    front: dict[str, Any] = {"target": API, "vcpus": 1, "order": "shared", "queue_limit": room}
    if door is not None:
        front["concurrency"] = door
    definition = document(actions, [front, {"target": SVC, "vcpus": 1, "order": "shared"}])
    machines = [*machines_named("api", 1), *machines_named("svc", 1)]
    return model_from(yaml.safe_dump(definition), machines)[0]


def calling(rate: float, **settings: Any) -> LoadModel:
    """A page that sets off another action and waits for it."""
    return model({
        "page": {"rate": str(rate), "request": {"at": API, "steps": [cpu(2)]},
                 "then": [{"action": "score", "wait": True}]},
        "score": {"runs_on": SVC, "request": {"steps": [cpu(10)]}},
    }, **settings)  # fmt: skip


def at_once(rate: float, **settings: Any) -> LoadModel:
    """The same page, with the work of the other service as its own step."""
    steps = [cpu(2), cpu(10, to=SVC)]
    return model({"page": {"rate": str(rate), "request": {"at": API, "steps": steps}}}, **settings)


def page(found: LoadModel) -> ActionLatency:
    return next(
        e
        for e in steady_latency(found, [a.rate for a in found.actions], "average")
        if e.action == "page"
    )


@pytest.mark.parametrize("door", [None, 3, 20])
@pytest.mark.parametrize("rate", [10, 50, 80, 90])
def test_it_is_the_same_system_however_it_is_written(rate: float, door: int | None) -> None:
    called, own = page(calling(rate, door=door)), page(at_once(rate, door=door))
    assert called.mean_ms == pytest.approx(own.mean_ms, rel=0.02)
    assert called.p95_ms == pytest.approx(own.p95_ms, rel=0.03)
    assert called.certain is own.certain


def test_the_service_that_is_waited_for_is_full_first() -> None:
    for found in (calling(50, door=20), at_once(50, door=20)):
        settled = steady_state(found, [a.rate for a in found.actions])
        first = limits_at(found, settled, settled)[0]
        assert (first.address, first.limit) == ("aws_instance.svc[0]", "cpu_ms_per_s")
        assert first.holds_until == pytest.approx(2.0, rel=0.01)


def test_a_page_has_no_answer_while_its_service_is_overloaded() -> None:
    found = calling(120)
    entry = page(found)
    assert entry.mean_ms is None
    assert entry.limited_by == ["aws_instance.svc[0]: CPU"]


def test_what_is_refused_at_the_door_never_asks_the_next_service() -> None:
    found = calling(120, door=10, room=40)
    run = simulate(found, Curve(60.0, [1.0] * 60, False))
    page_at, score_at = (next(i for i, a in enumerate(found.actions) if a.name == n)
                         for n in ("page", "score"))  # fmt: skip
    series = run.series
    assert series.served[score_at][-1] == pytest.approx(100, rel=0.02)
    assert series.served[page_at][-1] == pytest.approx(100, rel=0.02)
    assert series.errors[page_at][-1] == pytest.approx(1 / 6, abs=0.01)
    # The page's workers let ten in, so the service never has more than ten to do.
    assert series.mean[score_at][-1] <= 10 * 10 * 1.01


@pytest.mark.parametrize("by", ["steps", "then"])
@pytest.mark.parametrize("names", [("a", "b", "c"), ("c", "b", "a"), ("b", "c", "a")])
def test_what_one_service_refuses_never_asks_the_next(names: tuple[str, ...], by: str) -> None:
    """The first service does 100 a second of 150, so the second gets 100, whatever their names."""
    front, first, second = (f"aws_instance.{n}" for n in names)
    page: dict[str, Any] = {"rate": "150", "request": {"at": front, "steps": [cpu(1)]}}
    actions = {"page": page}
    if by == "steps":
        page["request"]["steps"] += [cpu(10, to=first), cpu(5, to=second)]
    else:
        page["then"] = [{"action": f"at_{n}", "wait": True} for n in names[1:]]
        for name, at, ms in ((names[1], first, 10), (names[2], second, 5)):
            actions[f"at_{name}"] = {"runs_on": at, "request": {"steps": [cpu(ms)]}}
    runtime = [{"target": a, "vcpus": 1, "queue_limit": 50} for a in (front, first, second)]
    machines = [m for n in names for m in machines_named(n, 1)]
    found = model_from(yaml.safe_dump(document(actions, runtime)), machines)[0]
    series = simulate(found, Curve(60.0, [1.0] * 60, False)).series
    use = {found.pools[s.pool].label: series.use[n][-1] for n, s in enumerate(found.stations)
           if s.dimension == "cpu_ms_per_s"}  # fmt: skip
    assert use[f"{second}[0]"] == pytest.approx(0.5, abs=0.01)
    page_at = next(i for i, a in enumerate(found.actions) if a.name == "page")
    assert series.errors[page_at][-1] == pytest.approx(1 / 3, abs=0.01)


@pytest.mark.parametrize("names", [("a", "b"), ("b", "a")])
def test_who_hands_work_over_stands_before_who_does_it(names: tuple[str, str]) -> None:
    """Of two that ask for the same nodes at once the first one gets the room, whatever its name."""
    front, worker = (f"aws_instance.{n}" for n in names)
    actions = {
        names[1]: {"runs_on": worker, "request": {"steps": [cpu(5)]}},
        names[0]: {
            "rate": "10",
            "request": {"at": front, "steps": [cpu(1)]},
            "then": [{"action": names[1]}],
        },
    }
    runtime = [{"target": a, "vcpus": 1} for a in (front, worker)]
    machines = [m for n in names for m in machines_named(n, 1)]
    found = model_from(yaml.safe_dump(document(actions, runtime)), machines)[0]
    assert [pool.label.partition("[")[0] for pool in found.pools] == [front, worker]


def test_a_request_that_misses_takes_all_that_follows() -> None:
    """Four in ten miss, and then take three steps; a hit takes none, so the median is a hit's."""
    after = {"share": 0.4, "on_miss": True}
    call = {"do": "call", "to": "service.other", "wait": "50ms", "send": 1, "receive": 1, **after}
    steps = [cpu(1), call, cpu(20, to=SVC, **after), {**call, "wait": "80ms"}]
    found = page(model({"page": {"rate": "0.01", "request": {"at": API, "steps": steps}}}))
    assert found.mean_ms == pytest.approx(1 + 0.4 * 150, rel=0.01)
    assert found.p50_ms is not None and found.p50_ms < 10
    assert found.p95_ms is not None and found.p95_ms > 200, "the slowest eighth of the misses"
