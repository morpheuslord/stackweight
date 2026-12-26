"""How uneven places come free behind a full limit, against exact results and played requests."""

from __future__ import annotations

import random
import statistics
from fractions import Fraction
from itertools import pairwise

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from support.comparing import compare, counted

from stackweight.timeline.bursts import bursts

AT_ONCE = 1e9


def exact(front: list[int], part: list[int], chance: Fraction) -> float:
    """Solve the equations of the process with fractions, in the order they are written down."""
    n = len(front)
    ups = [chance * front[n - m - 1] for m in range(n)] + [Fraction(0)]
    stays = [(1 - chance) * front[n - m - 1] for m in range(n)] + [Fraction(0)]
    downs = [Fraction(0), *map(Fraction, part)]
    found = [Fraction(1)]
    for up, down in zip(ups, downs[1:], strict=False):
        found.append(found[-1] * up / down)
    found = [w / sum(found) for w in found]
    rate = sum(p * (a + b) for p, a, b in zip(found, stays, downs, strict=True))
    ahead, so_far = [Fraction(0)], Fraction(0)
    for m in range(n):
        so_far += found[m] * (stays[m] + downs[m] - rate)
        ahead.append(ahead[-1] - so_far / (found[m] * ups[m]))
    middle = sum(p * x for p, x in zip(found, ahead, strict=True))
    ahead = [x - middle for x in ahead]
    follow = sum(p * a * x for p, a, x in zip(found, stays, ahead, strict=True))
    follow += sum(
        p * down * last for p, down, last in zip(found[1:], downs[1:], ahead, strict=False)
    )
    return float(1 + 2 * follow / rate)


@pytest.mark.parametrize("chance", [0.05, 0.2, 0.5, 0.9])
@pytest.mark.parametrize("places", [1, 4, 256])
def test_behind_one_server_the_runs_between_its_requests_leave_together(
    chance: float, places: int
) -> None:
    """Each end lets a run through, of a geometric length: (2 - p) / p."""
    assert bursts([AT_ONCE] * places, [40.0] * places, chance) == pytest.approx(
        (2 - chance) / chance, rel=1e-5
    )


def test_when_all_need_the_slow_part_or_none_does_there_are_no_bursts() -> None:
    assert bursts([50.0, 90.0], [20.0, 20.0], 1.0) == 1.0
    assert bursts([50.0, 90.0], [20.0, 20.0], 0.0) == 1.0


@settings(max_examples=60, deadline=None)
@given(
    st.lists(st.tuples(st.integers(1, 500), st.integers(1, 500)), min_size=1, max_size=12),
    st.integers(2, 97),
)
def test_it_solves_the_equations_of_the_process(rates: list[tuple[int, int]], chance: int) -> None:
    front, part = (sorted(side) for side in zip(*rates, strict=True))
    found = bursts([float(x) for x in front], [float(x) for x in part], chance / 100)
    assert found == pytest.approx(exact(front, part, Fraction(chance, 100)), rel=1e-6)


def test_it_is_how_much_a_played_count_varies() -> None:
    front, part, chance = [250.0, 500.0, 750.0, 1000.0], [44.0] * 4, 0.4
    rng, counts = random.Random(4), []
    slow, now, until, passed = 0, 0.0, 40.0, 0
    while len(counts) < 1500:
        quick = front[3 - slow] if slow < 4 else 0.0
        ends = part[slow - 1] if slow else 0.0
        now += rng.expovariate(quick + ends)
        while now > until:
            counts.append(passed)
            passed, until = 0, until + 40.0
        if rng.random() * (quick + ends) >= quick:
            slow, passed = slow - 1, passed + 1
        elif rng.random() < chance:
            slow += 1
        else:
            passed += 1
    varies = statistics.variance(counts) / statistics.mean(counts)
    assert bursts(front, part, chance) == pytest.approx(varies, rel=0.1)


def test_the_rarer_the_slow_part_the_longer_the_runs() -> None:
    found = [bursts([5000.0] * 6, [30.0] * 6, p / 100) for p in range(14, 98, 4)]
    assert all(rarer > commoner for rarer, commoner in pairwise(found))


@pytest.mark.parametrize("seed", [7400023, 7400036, 7500026])
def test_a_cache_behind_a_limit_answers_as_slowly_as_when_it_is_played(seed: int) -> None:
    """Most hit the cache; the rest hold the places for a busy service. Was 32 to 47% too low."""
    found = compare(counted("between", seed, 40_000, runs=3))
    average, *_ = found.times[0]
    assert abs(average) <= 0.18 + found.noise[0][0]
