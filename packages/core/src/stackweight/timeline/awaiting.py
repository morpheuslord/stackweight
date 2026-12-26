"""Requests that wait for the work of another action.

An action can set off another one and wait until it is done (``then`` with ``wait: true``): an
API calls a service of another deployment, that one a third. The work of the second belongs to
the second: it has its own action, its own machines and its own queue. But how long it takes, how
often it is asked for and whether it fails is part of the first one's story:

- the first is done no sooner than the second, with every queue the second meets now;
- a request that the first refuses never reaches the second, and one that is tried again does so
  again;
- what the second refuses, the first can't answer.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from stackweight.timeline.model import ActionModel, LoadModel

__all__ = ["Asked", "Reply", "asked", "awaited_first", "reached"]


@dataclass(frozen=True, slots=True)
class Reply:
    """How long an action takes that others wait for.

    Attributes:
        mean: Its average now, in milliseconds.
        variance: Its variance.
        rest: Its average when nothing else is running.
        action: The action, as its requests meet it now.
    """

    mean: float
    variance: float
    rest: float
    action: ActionModel


@dataclass(frozen=True, slots=True)
class Asked:
    """Where the runs of an action come from that others wait for.

    Attributes:
        own: The share of its runs that nobody waits for.
        by: The actions that wait, with the runs one of their events asks for.
    """

    own: float
    by: tuple[tuple[int, float], ...]


def asked(actions: Sequence[ActionModel]) -> dict[int, Asked]:
    """Return the actions that others wait for, and who does."""
    by: dict[int, list[tuple[int, float]]] = {}
    for i, action in enumerate(actions):
        for leg in action.legs:
            if leg.awaits >= 0:
                by.setdefault(leg.awaits, []).append((i, leg.share * leg.visits))
    out: dict[int, Asked] = {}
    for i, callers in by.items():
        runs = sum(actions[a].rate * times for a, times in callers)
        rate = actions[i].rate
        out[i] = Asked(max(0.0, 1 - runs / rate) if rate > 0 else 1.0, tuple(callers))
    return out


def awaited_first(actions: Sequence[ActionModel]) -> list[int]:
    """Return the positions of the actions, each after those it waits for; there is no circle."""
    out: dict[int, None] = {}

    def add(i: int) -> None:
        if i not in out:
            for leg in actions[i].legs:
                if leg.awaits >= 0:
                    add(leg.awaits)
            out[i] = None

    for i in range(len(actions)):
        add(i)
    return list(out)


def reached(model: LoadModel, i: int, *, closed: bool = False) -> dict[int, float]:
    """Return the actions an action waits for, at any depth, with the runs for one event of it.

    With ``closed`` only those whose requests are never more than the callers let through and that
    keep nobody waiting at a door or for a connection of their own: their queues are the only ones.
    """
    out: dict[int, float] = {}

    def follow(a: int, times: float) -> None:
        for leg in model.actions[a].legs:
            if leg.awaits < 0:
                continue
            handler = model.actions[leg.awaits].handler
            pool = model.pools[handler] if handler >= 0 else None
            if closed and (
                pool is None
                or pool.workers is not None
                or pool.connections
                or pool.group.elastic is not None
            ):
                continue
            runs = times * leg.share * leg.visits
            out[leg.awaits] = out.get(leg.awaits, 0.0) + runs
            follow(leg.awaits, runs)

    follow(i, 1.0)
    return out
