"""Where the instances of a group are at a moment, and the changes of their number.

Everything that keeps a number of machines, pods, nodes or units through a simulation says it in
these words, so that a result can tell all of them alike.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import NamedTuple

__all__ = ["Change", "Stand"]


@dataclass(frozen=True, slots=True)
class Change:
    """One change of the number of instances wanted.

    Attributes:
        at: When.
        before: The count before.
        after: The count after.
        metric: The reading that led to it; 0 when it was something else.
        why: The metric's name, or ``plan``, ``forecast``, ``work`` (the first instance for new
            work) or ``idle``. ``room`` and ``tasks`` are
            pods and tasks without a machine to run on.
        chance: A reading that is over its target by chance led to it, or its end.
        label: What the code calls the plan that did it.
    """

    at: float
    before: float
    after: float
    metric: float
    why: str = ""
    chance: bool = False
    label: str = ""


class Stand(NamedTuple):
    """How many instances of a group are where, in one step.

    Attributes:
        low: The fewest it may have then.
        high: The most.
        ready: Those that serve.
        starting: Those that are paid for and don't serve yet.
        draining: Those that finish their last requests.
        waiting: Those that are wanted and have no machine to run on.
        warm: Those that wait prepared beside the group.
    """

    low: float
    high: float
    ready: float
    starting: float = 0.0
    draining: float = 0.0
    waiting: float = 0.0
    warm: float = 0.0
