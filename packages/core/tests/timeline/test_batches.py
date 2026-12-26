"""Workers that take several messages at once, against a small simulator of only that."""

from __future__ import annotations

import heapq
import random
from dataclasses import replace

import pytest

from stackweight.timeline.batches import batches
from stackweight.timeline.queueing import Workers, in_system


def played(workers: int, size: int, use: float, count: int) -> tuple[float, float, float, float]:
    """Return the share that waits, the average wait, its square, and the wait for the batch."""
    rng = random.Random(7)
    queue: list[float] = []
    now = first = second = late = 0.0
    waits = taken = 0
    free = [0.0] * workers
    come = rng.expovariate(use * workers)
    while taken < count:
        now = heapq.heappop(free)  # this worker is the next to ask
        while come <= now or not queue:
            queue.append(come)
            come += rng.expovariate(use * workers)
        begins = max(now, queue[0])
        batch = [t for t in queue[:size] if t <= begins]
        del queue[: len(batch)]
        ends = begins
        for born in batch:
            waits += ends > born
            first += ends - born
            second += (ends - born) ** 2
            ends += rng.expovariate(1.0)
        late += sum(ends - born for born in batch)
        taken += len(batch)
        heapq.heappush(free, ends)
    return waits / taken, first / taken, second / taken, late / taken


@pytest.mark.parametrize(
    ("workers", "size", "use"),
    [(2, 10, 0.85), (4, 10, 0.6), (4, 10, 0.9), (8, 10, 0.85), (5, 3, 0.8), (3, 50, 0.85),
     (12, 10, 0.9), (40, 10, 0.95)],
)  # fmt: skip
def test_messages_wait_as_long_as_played(workers: int, size: int, use: float) -> None:
    inside = replace(Workers.of(workers, [], 1.0), batch=size)
    waits, first, second, late = played(workers, size, use, 150_000)
    present, held, taken = inside.at(use)
    rate = use * inside.full_rate
    assert held == pytest.approx(rate * workers / inside.full_rate, rel=0.02)
    assert taken == pytest.approx(waits, abs=0.04)
    wait = (present - held) / rate
    assert 1 + wait == pytest.approx(1 + first, rel=0.06)
    square = wait * wait / taken * (1 + inside.wait_scv(use))
    assert (1 + square) ** 0.5 == pytest.approx((1 + second) ** 0.5, rel=0.08)
    assert 1 + wait + inside.rest_of_batch(use).mean == pytest.approx(late, rel=0.08)


def test_batches_keep_a_second_worker_idle_while_messages_wait() -> None:
    found = batches(2, 10)
    assert found.busy[1] == pytest.approx(1)
    assert 1.8 < found.busy[2] < 1.9, "one worker may have both messages"
    assert found.busy[-1] == pytest.approx(2, abs=0.01)


def test_one_worker_or_one_message_at_a_time_is_a_plain_queue() -> None:
    alone = replace(Workers.of(1, [], 1.0), batch=10)
    assert alone.at(0.8)[0] == pytest.approx(in_system(1, 0.8), rel=0.01)
    assert Workers.of(4, [], 1.0).rest_of_batch(0.9).mean == 0


def test_a_backlog_is_taken_in_whole_batches() -> None:
    inside = replace(Workers.of(4, [], 2.0), batch=10)
    # Nine others, half of them after it, two seconds each.
    assert inside.rest_of_batch(0.95, sure=1.0, waiting=500).mean == pytest.approx(9, rel=0.02)


def test_several_messages_that_come_together_are_taken_together() -> None:
    inside = replace(Workers.of(4, [], 1.0), together=8)
    batched = replace(inside, batch=10)
    assert batched.at(0.6)[0] > inside.at(0.6)[0]
