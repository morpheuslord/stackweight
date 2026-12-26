"""How uneven the places behind a full limit come free.

A server that takes four requests at once is full. Most of its requests find their answer in a
cache and are done at once, the others wait for a busy database. When the last of the four places
is held for the database as well, nobody gets in until the database has finished one, and then
several quick ones pass one after the other. The places come free in bursts, so the line outside is
longer than one that moves at an even pace, although as many requests pass in the end.

How many pass is a Markov arrival process: its phase is the number of requests that are at the slow
part. How much their count varies in the long run, compared with a count of independent requests, is
the variance of that process (Neuts, 1979, "A versatile Markovian point process"). The phases go up
and down by one, so its equations are solved in one pass.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from itertools import accumulate
from typing import Final

__all__ = ["ALWAYS", "bursts"]

ALWAYS: Final = 0.98
"""A part that this share of the requests comes to is not a part for some of them."""


def bursts(front: Sequence[float], part: Sequence[float], chance: float) -> float:
    """Return how much more the number that gets through varies than independent requests would.

    That is the variance of their number over its average, over a long time. With one independent
    request after another it is 1; behind one server that ``chance`` of the requests come to, with
    all else done at once, it is ``(2 - chance) / chance``.

    Args:
        front: Requests a second that finish what all do, with 1, 2, ... requests at it.
        part: Requests a second that finish the slow part, with 1, 2, ... requests at it.
        chance: The share of the requests that has the slow part to do as well.
    """
    places = min(len(front), len(part))
    if chance >= ALWAYS or chance <= 0:
        return 1.0
    ups = [chance * front[places - m - 1] for m in range(places)] + [0.0]
    through = [up * (1 - chance) / chance for up in ups]
    downs = [0.0, *part[:places]]
    weights = [0.0, *accumulate(math.log(a / b) for a, b in zip(ups, downs[1:], strict=False))]
    most = max(weights)
    found = [math.exp(w - most) for w in weights]
    total = math.fsum(found)
    found = [w / total for w in found]
    leaving = [a + b for a, b in zip(through, downs, strict=True)]
    rate = math.fsum(p * each for p, each in zip(found, leaving, strict=True))
    more = [p * (each - rate) for p, each in zip(found, leaving, strict=True)]
    below, above = list(accumulate(more)), list(accumulate(reversed(more)))[::-1]
    ahead, before = [0.0], 0.0
    for m in range(places):
        # The two sums are the same but for their sign; the one over the rarer side is exact.
        before += found[m]
        so_far = below[m] if before < 0.5 else -above[m + 1]
        flow = found[m] * ups[m]
        ahead.append(ahead[-1] - so_far / flow if flow > 0 else ahead[-1])
    middle = math.fsum(p * x for p, x in zip(found, ahead, strict=True))
    follow = math.fsum(
        p * (stay * (x - middle) + down * (last - middle))
        for p, stay, down, x, last in zip(found, through, downs, ahead, [0.0, *ahead], strict=False)
    )
    return max(1 + 2 * follow / rate, 0.0)
