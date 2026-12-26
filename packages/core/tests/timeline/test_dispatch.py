"""How queues, limits and failures depend on how requests are handed out to a group.

The figures are compared with a simulator that plays every request
(:mod:`support.dispatch_simulator`) and shares no code with the model.
"""

from __future__ import annotations

import math
import random
from dataclasses import replace
from itertools import chain, pairwise

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from support.dispatch_simulator import Dies, Fleet, Joins, Leaves, play, spread
from support.dispatched import breaks_at, model_for, times_of

from stackweight.timeline.dispatch import Dispatch, Health
from stackweight.timeline.findings import find_problems
from stackweight.timeline.handed import Hand, compared, of_servers, picked, regular, turns_until
from stackweight.timeline.leaving import Leaving, blind, longer_than
from stackweight.timeline.profiles import Curve
from stackweight.timeline.queueing import erlang_c
from stackweight.timeline.scaling import Plan, Scaling, Step
from stackweight.timeline.simulate import Happening, Run, simulate
from stackweight.timeline.spreading import Spreading, at_rest, busiest_over
from stackweight.timeline.steady import handed_out, limits_at, steady_state
from stackweight.timeline.wandering import settled_queues, wandering_wait

CASES = {
    "round robin on one CPU": Fleet((6,), cpus=1, algorithm="round_robin"),
    "round robin by three nodes": Fleet((4,), algorithm="round_robin", balancers=3),
    "round robin, in order": Fleet((3,), cpus=1, shared=False, algorithm="round_robin"),
    "fewest requests": Fleet((4,), algorithm="least"),
    "fewest requests, two nodes": Fleet((8,), cpus=1, algorithm="least", balancers=2),
    "fewest requests, in order": Fleet((3,), cpus=1, shared=False, algorithm="least"),
    "fewest requests, uneven work": Fleet((4,), shared=False, varies=1.5, algorithm="least"),
    "better of two": Fleet((10,), cpus=1, algorithm="two"),
    "better of two, in order": Fleet((5,), shared=False, algorithm="two"),
    "better of two draws": Fleet((3,), cpus=1, algorithm="draws"),
    "better of two draws, two instances": Fleet((2,), algorithm="draws"),
    "better of two draws, in order": Fleet(
        (3,), cpus=1, shared=False, varies=0.5, algorithm="draws"
    ),
    "few places, in turn": Fleet((4,), places=8, pause=0.15, algorithm="round_robin"),
    "few places, fewest requests": Fleet((4,), places=8, pause=0.15, algorithm="least"),
    "few places, uneven work": Fleet((2,), places=6, pause=0.15, varies=1.5),
    "three places, uneven work": Fleet((2,), places=3, pause=0.05, varies=1.5, algorithm="least"),
    "a CPU limit, fewest requests": Fleet((3,), cpus=8, limit=1.0, work=0.1, algorithm="least"),
    "a CPU limit, in turn": Fleet((3,), cpus=8, limit=2.0, work=0.1, algorithm="round_robin"),
    "a CPU limit, short work": Fleet((4,), cpus=8, limit=2.0, work=0.02, algorithm="least"),
    "a CPU limit, short even work, in turn": Fleet(
        (4,), cpus=8, limit=1.0, work=0.02, varies=0.5, algorithm="round_robin"
    ),
    "half a CPU, long work": Fleet((4,), cpus=8, limit=0.5, work=0.1, algorithm="least"),
    "half a CPU, long work, in turn": Fleet(
        (4,), cpus=8, limit=0.5, work=0.1, algorithm="round_robin"
    ),
    "a zone with one, a zone with three": Fleet(
        (3, 1), algorithm="round_robin", balancers=2, cross_zone=False
    ),
    "two zones that keep to themselves": Fleet(
        (3, 3), cpus=1, algorithm="least", balancers=2, cross_zone=False
    ),
    "clients that stay for a request or two": Fleet(
        (4,), algorithm="two", clients=600, session=20.0
    ),
    "clients that stay": Fleet((4,), algorithm="round_robin", clients=240, session=15.0),
}


@pytest.mark.parametrize("load", [0.6, 0.85])
@pytest.mark.parametrize("name", CASES)
def test_response_times_agree_with_the_simulator(name: str, load: float) -> None:
    fleet = CASES[name]
    rate = breaks_at(fleet) * load
    seconds = max((30_000 if load < 0.7 else 60_000) / rate, 60 if fleet.clients else 0)
    # Where clients stay, single runs of this length are far apart: 184 to 277 ms in 24 of them.
    seeds = range(7, 13) if fleet.clients else (7,)
    times = [play(fleet, rate, seconds, seed).between(seconds / 12, math.inf) for seed in seeds]
    mean, high = spread(sorted(chain.from_iterable(times)))
    found = times_of(fleet, rate)
    assert found.mean_ms == pytest.approx(mean * 1000, rel=0.15)
    assert found.p95_ms == pytest.approx(high * 1000, rel=0.15)


@pytest.mark.parametrize("name", [name for name, fleet in CASES.items() if not fleet.clients])
def test_response_times_rise_without_jumps(name: str) -> None:
    """Clients that stay are left out: how even they are depends on the rate, and so the limit."""
    fleet = CASES[name]
    full = breaks_at(fleet)
    slack = [0.3 * 0.9**n for n in range(24)]  # each a tenth closer to full than the last
    found = [times_of(fleet, full * (1 - x)).mean_ms or 0.0 for x in slack]
    # Where a container is ahead of most queues, they show late and grow faster then: the simulator
    # has 1.15 between two of these loads for short work that comes evenly.
    most = 1.16 if name == "a CPU limit, short even work, in turn" else 1.13
    for before, after in pairwise(found):
        assert before < after < most * before


@pytest.mark.parametrize("servers", [1, 2, 8, 32])
@pytest.mark.parametrize("instances", [2, 3, 10, 40])
@pytest.mark.parametrize("algorithm", ["least_requests", "two_choices", "two_draws"])
def test_a_look_never_beats_one_line_nor_loses_to_chance(
    algorithm: str, instances: int, servers: int
) -> None:
    """One line for all servers is the best there is (Kingman); at random is the worst."""
    for use in (0.3, 0.5, 0.7, 0.8, 0.9, 0.95, 0.99):
        hand = Hand(algorithm, instances)  # type: ignore[arg-type]
        found = compared(of_servers(servers), hand, use)
        random = erlang_c(servers, use) / (servers * (1 - use))
        line = erlang_c(servers * instances, use) / (servers * instances * (1 - use))
        assert line * 0.92 <= found.waiting * random + 1e-6 <= random * 1.001 + 1e-6
        assert 0 <= found.chance <= 1
        blinder = compared(of_servers(servers), replace(hand, balancers=20), use)
        assert blinder.waiting >= found.waiting * 0.999


def test_two_choices_have_the_known_fixed_point() -> None:
    """With very many instances the share with k or more requests is ``use ** (2 ** k - 1)``."""
    use = 0.9
    queued = sum(use ** (2**k - 1) for k in range(2, 12))  # beyond the one at work
    found = compared(of_servers(1), Hand("two_choices", 400), use)
    assert found.waiting * use * use / (1 - use) == pytest.approx(queued, rel=0.02)


@pytest.mark.parametrize(
    ("use", "part", "waiting"),
    [
        (0.5, 0.5, 0.298),
        (0.8, 0.25, 2.140),
        (0.8, 0.5, 1.814),
        (0.9, 0.5, 4.378),
        (0.9, 0.75, 4.151),
    ],
)
def test_two_lines_of_which_only_some_requests_pick_the_shorter(
    use: float, part: float, waiting: float
) -> None:
    """The figures are those of the chain of two lengths, solved to ten digits by iteration."""
    found = compared(of_servers(1), Hand("least_requests", 2, picked=part), use)
    assert found.waiting * use * use / (1 - use) == pytest.approx(waiting, rel=0.04)


def test_a_draw_can_give_the_same_instance_twice() -> None:
    """With two instances that is every other request; with many it makes no difference."""
    for use in (0.6, 0.9):
        few = compared(of_servers(1), Hand("two_draws", 2), use)
        assert few == compared(of_servers(1), Hand("two_choices", 2, picked=0.5), use)
        assert few.waiting > compared(of_servers(1), Hand("two_choices", 2), use).waiting * 1.05
    many = [compared(of_servers(1), Hand(how, 400), 0.9) for how in ("two_draws", "two_choices")]
    assert many[0].waiting == pytest.approx(many[1].waiting, rel=0.02)


@pytest.mark.parametrize("algorithm", ["round_robin", "two", "least"])
@pytest.mark.parametrize("shared", [True, False])
def test_a_zone_queues_as_if_it_were_alone(algorithm: str, shared: bool) -> None:
    """What leaves the instances of one zone never comes to those of another."""
    rate = 0.85 * 2 * 2 / 0.05  # of which each zone gets half
    both = Fleet((3, 1), cross_zone=False, balancers=2, algorithm=algorithm, shared=shared,
                 varies=1.5)  # fmt: skip
    parts = steady_state(model_for(both, rate), [rate]).system.parts[0]
    for part, count in zip(parts, both.zones, strict=True):
        alone = Fleet((count,), algorithm=algorithm, shared=shared, varies=1.5)
        level = steady_state(model_for(alone, rate / 2), [rate / 2]).system.level[0]
        assert part.stations["level"][0] == pytest.approx(level, rel=1e-6)


def test_an_instance_with_a_weight_gets_its_requests_in_turn_as_well() -> None:
    """With weights 2, 1 and 1 the first gets every second request, the others every fourth.

    So their queues are those of two and of four alike instances with as many requests each.
    """
    weights = {"a": 2.0, "b": 1.0, "c": 1.0}
    fleet = Fleet((3,), cpus=1, shared=False, varies=0.5, algorithm="round_robin")
    rate = 0.8 * 2 / fleet.work
    model = model_for(fleet, rate)
    group = model.pools[0].group
    assert group.dispatch is not None
    group.dispatch = replace(group.dispatch, weights=weights, zones=())
    parts = steady_state(model, [rate]).system.parts[0]
    assert [part.zone for part in parts] == ["", "", ""]
    for part, (alike, each) in zip(parts, [(2, rate / 2), (4, rate / 4), (4, rate / 4)],
                                   strict=True):  # fmt: skip
        even = replace(fleet, zones=(alike,))
        level = steady_state(model_for(even, each * alike), [each * alike]).system.level[0]
        assert part.stations["level"][0] == pytest.approx(level, rel=1e-6)
    assert turns_until(0.5) == 2
    # One turn or two, as often: 1.5 turns, and a variance from which of them it is.
    assert 1 / turns_until(2 / 3) == pytest.approx(2 / 3 + 0.25 * 4 / 9)


def test_only_the_first_request_of_a_stay_is_handed_out() -> None:
    assert picked(10.0, 100.0, 0.0) == 1.0  # nobody stays
    assert picked(10.0, 0.0, 60.0) == 0.0  # each client sends many
    assert picked(10.0, 1e9, 60.0) == pytest.approx(1.0)
    assert picked(10.0, 10.0, 100.0) == pytest.approx(0.01)


def test_every_nth_request_of_a_random_stream() -> None:
    """The gaps are Erlang's, for which the queue with one server is known exactly."""
    use, turns = 0.8, 2
    low, high = 0.0, 1 - 1e-12
    for _ in range(200):  # the root of x = (turns / (turns + (1 - x) / use)) ** turns
        middle = (low + high) / 2
        if (turns / (turns + (1 - middle) / use)) ** turns > middle:
            low = middle
        else:
            high = middle
    exact = low / (1 - low) / (use / (1 - use))
    found = regular(1 / turns, 1.0, 1, use, shared=False)
    assert found.waiting * (1 / turns + 1) / 2 == pytest.approx(exact, rel=0.01)


# Shares -------------------------------------------------------------------------------------------


@settings(max_examples=60, deadline=None)
@given(
    zones=st.lists(st.integers(1, 6), min_size=1, max_size=3),
    counts=st.lists(st.integers(1, 30), min_size=1, max_size=8),
    sticky=st.sampled_from([0.0, 120.0]),
    slow=st.sampled_from([0.0, 60.0]),
    cross=st.booleans(),
    clients=st.sampled_from([0.0, 40.0]),
)
def test_shares_add_up(
    zones: list[int],
    counts: list[int],
    sticky: float,
    slow: float,
    cross: bool,
    clients: float,
) -> None:
    named = tuple((f"z{n}", float(count)) for n, count in enumerate(zones))
    dispatch = Dispatch("test", "round_robin", zones=named, cross_zone=cross, sticky=sticky,
                        slow_start=slow, clients=clients)  # fmt: skip
    spreading = Spreading(dispatch, sum(zones))
    for n, count in enumerate(counts):
        shares = spreading.step(n * 30.0, 30.0, count)
        assert sum(s.load for s in shares) == pytest.approx(1)
        assert sum(s.count for s in shares) == pytest.approx(count)
        assert all(s.load >= 0 and s.count > 0 for s in shares)
        assert len({s.key for s in shares}) == len(shares)


def test_without_cross_zone_the_small_zone_is_full_first() -> None:
    """The example of the Elastic Load Balancing guide: two targets and eight get half each."""
    given_zones = (("a", 2.0), ("b", 8.0))
    dispatch = Dispatch("test", zones=given_zones, cross_zone=False)
    each = {s.key: s.load / s.count for s in at_rest(dispatch, 10)}
    assert each == pytest.approx({"a": 0.25, "b": 0.0625})
    assert busiest_over(dispatch, 10) == pytest.approx(2.5)
    fleet = Fleet((3, 1), algorithm="round_robin", cross_zone=False, balancers=2)
    model = model_for(fleet, 1.0)
    settled = steady_state(model, [1.0])
    limit = limits_at(model, settled, settled)[0]
    assert limit.holds_until == pytest.approx(fleet.capacity / 2, rel=0.01)
    even = model_for(replace(fleet, cross_zone=True), 1.0)
    settled = steady_state(even, [1.0])
    assert limits_at(even, settled, settled)[0].holds_until == pytest.approx(fleet.capacity)
    told = handed_out(model)[0]
    assert (told.by, told.busiest, told.zones) == ("the test's balancer", 2.0, {"0": 3, "1": 1})


@pytest.mark.parametrize("how", [{"session": 120.0, "clients": 600}, {"slow_start": 200.0}])
def test_a_new_instance_fills_up_as_in_the_simulator(how: dict[str, float]) -> None:
    fleet = Fleet((3,), algorithm="round_robin", work=0.02, events=(Joins(100, 1),), **how)
    played = play(fleet, 60, 460, seed=5)
    dispatch = Dispatch("test", "round_robin", sticky=fleet.session, slow_start=fleet.slow_start)
    spreading = Spreading(dispatch, 3)
    for start in range(0, 460, 20):
        shares = spreading.step(start, 20, 3 if start < 100 else 4)
        if start >= 100 and start % 60 == 40:
            new = sum(s.load for s in shares if s.fresh) if len(shares) > 1 else 0.25
            assert new == pytest.approx(played.share({3}, start, start + 20), abs=0.04)


def test_short_stays_are_no_overload_for_good() -> None:
    """The busiest of ten gets 15% more than it can do, but for as long as clients stay only."""
    fleet = Fleet((10,), cpus=4, work=0.1, algorithm="round_robin", clients=150, session=20.0)
    rate = fleet.capacity * 0.8
    assert rate > 0.95 * breaks_at(replace(fleet, session=1e6))
    played = [play(fleet, rate, 900, seed=n).between(60, math.inf) for n in (1, 2)]
    mean, high = spread(sorted(played[0] + played[1]))
    found = times_of(fleet, rate)
    assert found.mean_ms == pytest.approx(mean * 1000, rel=0.2)
    assert found.p95_ms == pytest.approx(high * 1000, rel=0.25)
    over = times_of(fleet, fleet.capacity * 0.9)
    assert over.mean_ms is not None
    assert over.mean_ms < 4000
    assert times_of(replace(fleet, session=86_400.0), fleet.capacity * 0.9).mean_ms is None


def test_hashed_clients_that_come_and_go_are_no_overload_for_good() -> None:
    """Whoever comes next has another key, so the busiest instance changes as with any clients."""
    fleet = Fleet((6,), work=0.1, varies=1.5, algorithm="hash", clients=200, session=60.0)
    rate = fleet.capacity * 0.85
    runs = [spread(play(fleet, rate, 1200, seed=n).between(120, math.inf))[0] for n in range(8)]
    found = times_of(fleet, rate).mean_ms
    assert found == pytest.approx(1000 * sum(runs) / len(runs), rel=0.3)
    assert found == pytest.approx(
        times_of(replace(fleet, algorithm="random"), rate).mean_ms, rel=0.1
    )


@given(
    use=st.floats(0.3, 0.95), deviation=st.floats(0.05, 0.4), stays=st.floats(1, 600),
)  # fmt: skip
def test_a_wandering_load_makes_requests_wait(use: float, deviation: float, stays: float) -> None:
    wait = wandering_wait(use, deviation, stays)
    assert wait >= 0
    assert wandering_wait(use, deviation, 2 * stays) == pytest.approx(2 * wait)
    assert wandering_wait(use, deviation * 1.1, stays) >= wait * (1 - 1e-9)
    assert wandering_wait(min(use * 1.05, 0.99), deviation, stays) >= wait * (1 - 1e-9)
    # Close to full it is what its variance over a long time makes of it (Kingman).
    full = wandering_wait(0.999, 0.4, 1.0)
    assert full == pytest.approx(0.999 * 0.4**2 / 0.001, rel=0.05)


@pytest.mark.parametrize("load", [0.5, 0.85])
def test_a_limit_of_part_of_a_cpu_doesnt_slow_a_request_alone(load: float) -> None:
    """With one place there is never more than one CPU in use, and the limit is 1.5."""
    fleet = Fleet((2,), cpus=8, limit=1.5, places=1, work=0.05)
    most = 2 / fleet.work
    assert breaks_at(fleet) == pytest.approx(most, rel=0.01)
    mean, _ = spread(play(fleet, most * load, 900, seed=3).between(60, math.inf))
    assert times_of(fleet, most * load).mean_ms == pytest.approx(mean * 1000, rel=0.15)


def test_queues_of_instances_that_take_turns() -> None:
    queues = settled_queues([1.2, 0.8, 0.6], [1, 1, 2], 10.0)
    even = sum(q * n for q, n in zip(queues, [1, 1, 2], strict=True)) / 4
    assert queues == pytest.approx([even + 2, 0, 0], abs=0.01)
    assert settled_queues([0.9, 0.7], [1, 1], 10.0) == [0, 0]


# Through time -------------------------------------------------------------------------------------


def flat(seconds: float, step: float = 10.0) -> Curve:
    return Curve(step, [1.0] * int(seconds / step), repeats=False)


def average(values: list[float], start: float, end: float, step: float = 10.0) -> float:
    part = values[int(start / step) : int(end / step)]
    return sum(part) / len(part)


def test_dead_instances_get_requests_until_a_check_notices() -> None:
    health = Health(every=30, fails_after=2, joins_after=5, timeout=5)
    fleet = Fleet((4,), algorithm="round_robin",
                  events=(Dies(300, 600, 0, 1, health.notices),))  # fmt: skip
    rate = fleet.capacity * 0.6
    played = play(fleet, rate, 900, seed=3)
    model = model_for(fleet, rate, health)
    run = simulate(model, flat(900), happenings=[Happening((0,), 300, 600, 0.75, 1.0)])
    errors = run.series.errors[0]
    assert average(errors, 300, 350) == pytest.approx(played.errors(300, 350), abs=0.03)
    assert average(errors, 360, 900) == pytest.approx(0, abs=1e-6)
    for start, end in ((100, 300), (360, 600), (760, 900)):
        mean, high = spread(played.between(start, end))
        assert average(run.series.mean[0], start, end) == pytest.approx(mean * 1000, rel=0.15)
        assert average(run.series.p95[0], start, end) == pytest.approx(high * 1000, rel=0.15)
    told = next(f for f in find_problems(model, run) if f.kind == "unnoticed")
    assert "takes about 50 s to notice" in told.message
    assert run.series.ready[0][70] == 3, "back only after five good checks"


@pytest.mark.parametrize("event", [(1500, 2820, 0.0, 1.0), (1500, 2820, 1.0, 3.0)])
def test_nothing_is_wrong_before_an_event(event: tuple[float, float, float, float]) -> None:
    """Quiet steps are played together, and no line joins them to what comes then."""
    fleet = Fleet((1,), cpus=1, algorithm="round_robin", pause=0.2)
    hit = 0 if event[2] < 1 else 1  # the group, or the service it calls
    curve = Curve(60, [1.0] * 60, repeats=False)
    run = simulate(model_for(fleet, 6.0), curve, happenings=[Happening((hit,), *event)])
    times, errors = run.series.mean[0], run.series.errors[0]
    assert times[:25] == pytest.approx([times[0]] * 25, rel=1e-3)
    assert max(errors[:25]) == 0
    assert (errors[25], times[25] > 2 * times[24]) == ((1, False) if hit == 0 else (0, True))


def test_an_instance_that_nobody_missed_is_back_at_once() -> None:
    """A minute of trouble is over before two failed checks, so five good ones aren't needed."""
    health = Health(every=60, fails_after=2, joins_after=5, timeout=5)
    fleet = Fleet((4,), algorithm="round_robin")
    run = simulate(model_for(fleet, fleet.capacity * 0.6, health), flat(900),
                   happenings=[Happening((0,), 300, 360, 0.75, 1.0)])  # fmt: skip
    errors, ready = run.series.errors[0], run.series.ready[0]
    assert average(errors, 300, 360) == pytest.approx(0.25, abs=0.002)
    assert max(errors[36:]) == 0
    assert (ready[35], ready[36]) == (3, 4)


def test_a_balancer_that_tries_again_loses_nothing() -> None:
    health = Health(every=10, fails_after=3, joins_after=1, retried=True)
    fleet = Fleet((4,), algorithm="round_robin")
    model = model_for(fleet, fleet.capacity * 0.5, health)
    run = simulate(model, flat(600), happenings=[Happening((0,), 300, 400, 0.75, 1.0)])
    assert max(run.series.errors[0]) < 1e-6


@pytest.mark.parametrize(
    ("zones", "cross_zone", "gone"), [((4,), True, 3), ((8,), True, 2), ((1, 3), False, 3)]
)
def test_several_that_die_are_noticed_one_by_one(
    zones: tuple[int, ...], cross_zone: bool, gone: int
) -> None:
    """Each has checks of its own; those not noticed yet get more of what the others got."""
    rng = random.Random(5)
    health = Health(every=30, fails_after=2, joins_after=5, timeout=5)
    named = tuple((str(n), float(count)) for n, count in enumerate(zones))
    dispatch = Dispatch("test", zones=named, cross_zone=cross_zone, health=health)
    alive, lost = sum(zones) - gone, 0.0
    for _ in range(4000):
        last = 0.0
        out = sorted(30 * rng.random() + 30 + 5 for _ in range(gone))
        for left, at in zip(range(gone, 0, -1), out, strict=True):
            lost += (at - last) * (left / (alive + left) if cross_zone else 1 / 2) / 4000
            last = at
    count = sum(zones)
    found = blind(dispatch, 0, 600, alive / count, 0, 600, "" if cross_zone else "1", count)
    assert found * 600 == pytest.approx(lost, rel=0.03)


def test_a_balancer_opens_to_all_when_too_few_are_healthy() -> None:
    health = Health(every=10, fails_after=3, joins_after=1, open_below=0.5)
    dispatch = Dispatch("test", health=health)
    assert blind(dispatch, 0, 600, 0.75, 300, 10) == 0
    assert blind(dispatch, 0, 600, 0.25, 300, 10) == pytest.approx(0.75)


def test_a_zone_that_is_gone_takes_its_instances() -> None:
    fleet = Fleet((2, 2), algorithm="round_robin", cross_zone=False, balancers=2)
    model = model_for(fleet, fleet.capacity * 0.4)
    run = simulate(model, flat(600), happenings=[Happening((0,), 300, 400, 0.5, 1.0, zone="0")])
    cpu = model.pools[0].cpu
    assert cpu is not None
    assert run.series.use[cpu][20] == pytest.approx(0.4, rel=0.01)
    assert run.series.use[cpu][35] == pytest.approx(0.8, rel=0.01)
    assert run.series.ready[0][35] == 2


def test_a_small_zone_that_is_gone_takes_its_whole_share() -> None:
    """Each of two zones gets half, so half fails until a check notices, not one in four."""
    health = Health(every=30, fails_after=2, joins_after=5)
    fleet = Fleet((3, 1), algorithm="round_robin", cross_zone=False, balancers=2)
    model = model_for(fleet, fleet.capacity * 0.3, health)
    happening = Happening((0,), 300, 600, 0.75, 1.0, zone="1")
    run = simulate(model, flat(1200), happenings=[happening])
    errors, busiest = run.series.errors[0], run.series.uneven[0]
    assert average(errors, 300, 340) == pytest.approx(0.5, abs=0.002)
    assert busiest[70] == pytest.approx(1), "the other zone alone until five checks were good"
    assert busiest[-1] == pytest.approx(busiest[0]) == pytest.approx(2)


def test_an_instance_comes_back_where_it_was() -> None:
    dispatch = Dispatch("test", zones=(("a", 3.0), ("b", 1.0)), cross_zone=False)
    spreading = Spreading(dispatch, 4)
    before = spreading.step(0, 10, 4)
    spreading.step(10, 10, 3)
    assert spreading.step(20, 10, 4) == before
    spreading.step(30, 10, 7)  # more than there were: the zone with the fewest first
    assert [cohort.count for cohort in spreading.cohorts] == [4, 3]


def scaled(fleet: Fleet, factor: float, **more: object) -> Run:
    """Run a group whose rule adds two instances at once when its CPU passes 70%."""
    model = model_for(fleet, fleet.capacity * 0.5, **more)  # type: ignore[arg-type]
    model.pools[0].group.scaling = Scaling(
        "steps", 4, 6, steps=(Step(70, add=2),), under=0.0, period=10, cooldown_out=600
    )
    model.pools[0].group.ready_after = 30
    values = [1.0] * 60 + [factor] * 120
    return simulate(model, Curve(10, values, repeats=False))


def test_clients_that_stay_keep_new_instances_idle() -> None:
    fleet = Fleet((4,), algorithm="round_robin")
    alone, stays = scaled(fleet, 1.8), scaled(replace(fleet, session=900.0), 1.8)
    assert alone.series.ready[0][-1] == stays.series.ready[0][-1] == 6
    assert alone.series.use[0][80] == pytest.approx(0.6, abs=0.02)
    assert stays.series.use[0][80] > 0.75, "the older ones still have most of the clients"
    assert stays.series.uneven[0][80] > 1.25


def test_new_instances_wait_for_a_good_check() -> None:
    fleet = Fleet((4,), algorithm="round_robin")
    checks = Health(every=30, fails_after=2, joins_after=5, new_after=2)
    plain, checked = scaled(fleet, 1.8), scaled(fleet, 1.8, health=checks)
    first = [run.series.ready[0].index(6) for run in (plain, checked)]
    assert first[1] - first[0] == pytest.approx(45 / 10, abs=1)


def test_instances_that_leave_are_paid_until_they_are_drained() -> None:
    leaving = Leaving(300)
    leaving.leave(100, 2)
    assert leaving.still(399) == 2
    assert leaving.still(400) == 0
    model = model_for(Fleet((4,), algorithm="round_robin"), 80, drain=300.0)
    model.pools[0].group.scaling = Scaling("target", 2, 6, target=50.0, period=60, points_in=2)
    model.pools[0].group.ready_after = 0
    run = simulate(model, Curve(60, [1.0] * 30 + [0.4] * 40, repeats=False))
    ready, paid = run.series.ready[0], run.series.paid[0]
    down = next(n for n in range(30, 70) if ready[n] < ready[29])
    assert paid[down] > ready[down], "still there while their last requests end"
    assert paid[-1] == ready[-1]


def test_those_cut_off_took_as_long_as_before() -> None:
    """Two of three go and the last is too busy, which the requests of the two never meet."""
    fleet = Fleet((3,), cpus=16, work=2.0, algorithm="round_robin", events=(Leaves(300, 2, 2.0),))
    rate = fleet.capacity * 0.5
    lost = [len(play(fleet, rate, 320, seed=seed).failed) for seed in range(12)]
    model = model_for(fleet, rate, drain=2.0)
    less = Plan(cron="5 0 * * *", min=1.0, max=1.0, count=1.0)
    more = Plan(cron="0 12 * * *", min=3.0, max=3.0, count=3.0)
    model.pools[0].group.scaling = Scaling("plan", 1, 3, plans=(less, more))
    run = simulate(model, flat(400))
    failed = sum(run.series.errors[0]) * 10 * rate
    assert failed == pytest.approx(sum(lost) / len(lost), rel=0.2)


def test_requests_on_an_instance_that_dies_fail() -> None:
    fleet = Fleet((4,), cpus=16, work=8.0, algorithm="round_robin",
                  events=(Dies(300, 600, 0, 1, 0.0),))  # fmt: skip
    rate = fleet.capacity * 0.5
    lost = [len(play(fleet, rate, 340, seed=seed).failed) for seed in range(12)]
    health = Health(every=0.0, fails_after=1, joins_after=1)
    happening = Happening((0,), 300, 600, 0.75, 1.0)
    run = simulate(model_for(fleet, rate, health), flat(600), happenings=[happening])
    failed = sum(run.series.errors[0]) * 10 * rate
    assert failed == pytest.approx(sum(lost) / len(lost), rel=0.2)


def test_requests_longer_than_the_drain_are_cut_off() -> None:
    """What is lost is the part of the requests in progress that lasts longer than the drain."""
    fleet = Fleet((4,), cpus=4, work=2.0, algorithm="round_robin", events=(Leaves(200, 2, 1.0),))
    lost = [len(play(fleet, 3.0, 400, seed=seed).failed) for seed in range(12)]
    mean = 2.0  # nothing waits here, so a request takes as long as its work
    expected = 2 * 3.0 / 4 * longer_than(mean, mean * mean, 1.0)
    assert sum(lost) / len(lost) == pytest.approx(expected, rel=0.35)
    assert longer_than(2.0, 4.0, 1.0) == pytest.approx(2 * math.exp(-0.5), rel=1e-3)
    assert longer_than(2.0, 0.0, 3.0) == 0
