"""How long instances serve requests, on platforms that bill the time in which one does.

An instance costs from the start of a request until it has none left, however many overlap. One
that takes a single request at a time has one for the time they take. One that takes many has none
while nobody uses its CPUs, as the queue at so many CPUs says, and nobody waits for others, which
is ``exp(-n)`` of the time with ``n`` waiting on average.
"""

from __future__ import annotations

import math
import re
from typing import Final

__all__ = ["BY_REQUEST", "CLOUD_RUN_STEP_S", "idle_instances", "serving_instances"]

BY_REQUEST: Final = re.compile(r"^google_(cloud_run\w*|cloudfunctions2)_\w+$")
"""What starts an instance for a request that finds none with room."""

CLOUD_RUN_STEP_S: Final = 0.1
"""Cloud Run rounds the time an instance is billed for up to so many seconds."""


def serving_instances(
    count: float,
    per_s: float,
    waits_s: float,
    work_s: float,
    *,
    cpus: float,
    places: float | None,
    step: float = 0.0,
) -> float:
    """Return how many instances are billed for on average.

    Args:
        count: Instances the requests are spread over.
        per_s: Requests a second on all of them.
        waits_s: Seconds a request spends waiting for others.
        work_s: CPU seconds it needs.
        cpus: CPUs of one instance.
        places: Requests one of them takes at once; None for no limit.
        step: Seconds that each stretch of serving is rounded up to.
    """
    if count <= 0 or per_s <= 0:
        return 0.0
    each = per_s / count
    if places == 1:
        free = 1 - each * (waits_s + work_s / min(cpus, 1.0))
    else:
        free = _unused(each * work_s, cpus) * math.exp(-each * waits_s)
    if free <= 0:
        return count
    # With room for one, a request only goes where nobody is; else it may find others there.
    begins = each if places == 1 else each * free
    long = (1 - free) / begins
    if step > 0 and long > 0:
        over = step / -math.expm1(-step / long) - long  # stretches of many lengths, rounded up
        # A request that comes in what is paid already adds nothing for that time.
        free *= math.exp(-over * begins / free)
    return count * (1 - free)


def idle_instances(least: float, count: float, serving: float) -> float:
    """Return how many of the least number to keep have no request on average.

    Any instance counts towards that number, so only what is missing from it at a moment idles.

    Args:
        least: Instances that are kept, busy or not.
        count: Instances there are.
        serving: Those of them with a request, on average.
    """
    there = max(1, round(count))
    share = min(max(serving / there, 0.0), 1.0)
    if least <= 0 or share >= 1:
        return 0.0
    chance = (1 - share) ** there  # that none serves, then one, and so on
    idle = 0.0
    for serves in range(min(math.ceil(least), there + 1)):
        idle += (least - serves) * chance
        chance *= (there - serves) / (serves + 1) * share / (1 - share)
    return idle


def _unused(work: float, cpus: float) -> float:
    """Return the share of the time in which nobody uses a number of CPUs."""
    servers = max(1, math.ceil(cpus - 1e-9))
    work *= servers / cpus  # a part of a CPU takes longer
    if work >= servers:
        return 0.0
    term = total = 1.0
    for k in range(1, servers):
        term *= work / k
        total += term
    return 1 / (total + term * work / servers / (1 - work / servers))
