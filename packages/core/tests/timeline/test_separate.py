"""Trying a change plays only the parts of a stack that it is in, with the figures of the whole."""

from __future__ import annotations

import copy
import math
from collections.abc import Callable
from dataclasses import replace
from decimal import Decimal
from itertools import product
from pathlib import Path
from typing import Any

import pytest
from support.platform_stack import platform
from support.realism import catalog, official_prices

import stackweight.timeline.play as playing
import stackweight.timeline.separate as separate
from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.load.definitions import compile_definitions
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.scenario.evaluator import Evaluator
from stackweight.scenario.model import Scenario
from stackweight.timeline.model import LoadModel
from stackweight.timeline.result import Timeline
from stackweight.timeline.separate import Separately, of_part, places_of
from stackweight.timeline.simulate import Run, simulate

SYSTEMS = Path(__file__).parent.parent / "fixtures" / "systems"
SPIKE = (
    "{kind: spike, begin: 0.5, to: 5, at: 20m, rise: 1m, hold: 20m, fall: 2m, "
    "duration: 80m, step: 30s}"
)
DAY = "{kind: day, peak: 3, trough: 0.2, peak_hour: 20, step: 10m}"


class Caught:
    """The trials of an evaluation, and how many actions each run was of."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.runs: list[int] = []
        self.trials: list[Separately] = []

        def counted(model: LoadModel, *args: Any, **kwargs: Any) -> Run:
            self.runs.append(len(model.actions))
            return simulate(model, *args, **kwargs)

        def kept(*args: Any) -> Separately:
            self.trials.append(Separately(*args))
            return self.trials[-1]

        monkeypatch.setattr(separate, "simulate", counted)
        monkeypatch.setattr(playing, "Separately", kept)


type Evaluate = Callable[[Path, str], Timeline]


@pytest.fixture
def caught(monkeypatch: pytest.MonkeyPatch) -> Caught:
    return Caught(monkeypatch)


@pytest.fixture(scope="module")
def evaluate() -> Evaluate:
    evaluator = Evaluator(catalog(), official_prices(), LibraryBenchmarks.load_builtin())

    def run(folder: Path, load: str) -> Timeline:
        found = evaluator.evaluate(
            parse_stack(folder, ParseOptions()), Scenario(name="x"), compile_definitions(load),
            with_sweep=False,
        )  # fmt: skip
        assert found.timeline is not None
        return found.timeline

    return run


def shop(name: str, profile: str) -> tuple[Path, str]:
    load = (SYSTEMS / name / "load.yaml").read_text(encoding="utf-8")
    kept = [line for line in load.splitlines() if not line.startswith("load_profile:")]
    return SYSTEMS / name, "\n".join([*kept, f"load_profile: {profile}", ""])


def whole(trials: Separately, model: LoadModel) -> Run:
    return simulate(
        copy.deepcopy(model), trials.curve, per_action=trials.per_action,
        happenings=trials.happenings, cold_cache=trials.profile.cold_cache,
        clock=trials.profile.clock,
    )  # fmt: skip


def raised(model: LoadModel, p: int) -> LoadModel:
    """Return a model in which a group begins with one instance more."""
    out = copy.deepcopy(model)
    pool = out.pools[p]
    assert pool.group.scaling is not None
    pool.group.scaling = replace(pool.group.scaling, min=pool.group.scaling.min + 1)
    pool.instances = max(pool.instances, pool.group.scaling.min)
    return out


def test_services_side_by_side_are_parts_of_their_own(
    evaluate: Evaluate, caught: Caught, tmp_path: Path
) -> None:
    evaluate(tmp_path, platform(tmp_path, 3, SPIKE))
    model = caught.trials[0].model
    places = places_of(model)
    assert [len(p.actions) for p in places] == [1, 1, 1, 0]  # and what nobody uses
    assert sorted(p for place in places for p in place.pools) == list(range(len(model.pools)))
    everything = [s for place in places for s in place.stations]
    assert sorted(everything) == list(range(len(model.stations)))
    # A queue that one service fills and another empties ties them together.
    model.actions[0].feeds = frozenset({"aws_sqs_queue.x"})
    model.actions[2].queues = frozenset({"aws_sqs_queue.x"})
    assert [p.actions for p in places_of(model)] == [(0, 2), (1,), ()]


@pytest.mark.parametrize("name", ["scaling_shop", "scaling_kinds", "photo_shop"])
def test_a_part_that_is_everything_is_the_model_itself(
    name: str, evaluate: Evaluate, caught: Caught
) -> None:
    evaluate(*shop(name, SPIKE))
    model = caught.trials[0].model
    counts = (len(model.pools), len(model.stations), len(model.actions))
    everything = separate.Place(*(tuple(range(n)) for n in counts))
    assert replace(of_part(model, everything), gaps=model.gaps, facts=model.facts) == model


@pytest.mark.parametrize(
    ("name", "profile"),
    [*product(["scaling_shop", "scaling_kinds"], [SPIKE, DAY]), ("platform", SPIKE)],
)
def test_the_parts_do_what_they_do_in_the_whole(
    name: str, profile: str, evaluate: Evaluate, caught: Caught, tmp_path: Path
) -> None:
    given = (
        (tmp_path, platform(tmp_path, 3, profile)) if name == "platform" else shop(name, profile)
    )
    evaluate(*given)
    trials = caught.trials[0]
    model = trials.model
    groups = [p for p, x in enumerate(model.pools) if x.group.scaling and x.group.scaling.acts]
    for p in groups[:3]:
        changed = raised(model, p)
        apart, together = trials.play(changed), whole(trials, changed)
        for figures in ("paid", "ready"):
            mine, other = getattr(apart.series, figures), getattr(together.series, figures)
            for a, b in zip(mine, other, strict=True):
                assert math.fsum(a) == pytest.approx(math.fsum(b), rel=0.005)
        for figures in ("use", "served", "mean", "p95"):
            mine, other = getattr(apart.series, figures), getattr(together.series, figures)
            for a, b in zip(mine, other, strict=True):
                assert max(a) == pytest.approx(max(b), rel=0.01, abs=1e-6)
        assert {k: len(v) for k, v in apart.changes.items()} == pytest.approx(
            {k: len(v) for k, v in together.changes.items()}, abs=1
        )


def test_only_what_a_change_is_in_is_played_and_only_once(
    evaluate: Evaluate, caught: Caught, tmp_path: Path
) -> None:
    timeline = evaluate(tmp_path, platform(tmp_path, 4, SPIKE))
    assert timeline.survival is not None
    assert timeline.survival.holds
    assert set(caught.runs) == {1}  # the stack as it is was played before, for the result
    trials, before = caught.trials[0], len(caught.runs)
    p = next(p for p, pool in enumerate(trials.model.pools) if pool.group.scaling is not None)
    first = trials.play(raised(trials.model, p))
    again = trials.play(raised(trials.model, p))
    assert first.series.mean == again.series.mean
    assert len(caught.runs) - before <= 1
    assert trials.play(copy.deepcopy(trials.model)) is trials.usual


def test_scaling_that_is_early_makes_queues_shorter_as_if_it_was_played(
    evaluate: Evaluate, caught: Caught, tmp_path: Path
) -> None:
    """Only the late case is played, and the early one follows from it."""
    evaluate(tmp_path, platform(tmp_path, 4, SPIKE))
    trials = caught.trials[0]
    waiting = trials.usual.wait_for_scaling(trials.model)
    assert waiting
    before = len(caught.runs)
    usual, early, late, by_chance = trials.lucky(waiting)
    assert not by_chance
    assert len(caught.runs) - before <= len(trials.places)
    real = simulate(
        copy.deepcopy(trials.model), trials.curve, per_action=trials.per_action, luck=-1.0
    ).series
    for now, sooner, later, played in zip(usual.p95, early.p95, late.p95, real.p95, strict=True):
        assert all(a <= b for a, b in zip(sooner, now, strict=True))
        assert math.fsum(sooner) == pytest.approx(math.fsum(played), rel=0.15)
        assert math.fsum(sooner) < math.fsum(now) < math.fsum(later)


def test_no_run_is_used_for_another_change(
    evaluate: Evaluate, caught: Caught, tmp_path: Path
) -> None:
    """Whatever differs in a part makes it be played again."""
    evaluate(tmp_path, platform(tmp_path, 2, SPIKE))
    trials = caught.trials[0]
    place = next(place for place in trials.places if place.actions)
    group = next(p for p in place.pools if trials.model.pools[p].group.scaling is not None)

    def ready_later(model: LoadModel) -> None:
        model.pools[group].group.ready_after += 60

    def fewer(model: LoadModel) -> None:
        model.pools[group].instances += 1

    def larger(model: LoadModel) -> None:
        model.stations[place.stations[0]].capacity *= 2

    def longer(model: LoadModel) -> None:
        model.actions[place.actions[0]].legs[0].base_ms += 5

    def patient(model: LoadModel) -> None:
        model.clients = model.clients.model_copy(update={"timeout": 7.0})

    for change in (ready_later, fewer, larger, longer, patient):
        changed = copy.deepcopy(trials.model)
        change(changed)
        before = len(caught.runs)
        trials.play(changed)
        assert len(caught.runs) > before, change.__name__


def test_a_change_may_not_tie_parts_together(
    evaluate: Evaluate, caught: Caught, tmp_path: Path
) -> None:
    evaluate(tmp_path, platform(tmp_path, 2, SPIKE))
    trials = caught.trials[0]
    changed = copy.deepcopy(trials.model)
    for action in changed.actions:
        action.feeds = frozenset({"aws_sqs_queue.x"})
    with pytest.raises(ValueError, match="as they are"):
        trials.play(changed)


def test_an_empty_cache_keeps_the_stack_in_one_piece(evaluate: Evaluate, caught: Caught) -> None:
    profile = "{kind: day, peak: 5, trough: 0.3, step: 10m, cold_cache: {at: 12h, warms_in: 20m}}"
    evaluate(*shop("scaling_shop", profile))
    assert len(caught.trials[0].places) == 1


def test_a_change_costs_what_it_changes_wherever_it_is_told(
    evaluate: Evaluate, tmp_path: Path
) -> None:
    """The groups it is not in cost the same with and without it, to the cent."""
    timeline = evaluate(tmp_path, platform(tmp_path, 9, DAY.replace("step: 10m", "step: 1m")))
    alone = {fix.do: fix.usd_per_month for f in timeline.findings for fix in f.fixes or []}
    assert timeline.survival is not None
    both = [step for step in timeline.survival.steps if step.do in alone]
    assert len(both) > 1
    for step in both:
        assert step.usd_per_month is not None
        assert alone[step.do] == pytest.approx(step.usd_per_month, abs=Decimal("0.02"))
