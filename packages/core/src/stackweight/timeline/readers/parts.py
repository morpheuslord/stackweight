"""What the readers of every platform share: blocks, durations, schedules and joining rules."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import replace
from typing import Any, Final

from stackweight.models.values import Unknown
from stackweight.timeline.links import Links, at, number, text
from stackweight.timeline.scaling import Plan, Scaling, Step, Unread

__all__ = [
    "NO_STEP",
    "blocks",
    "bounds",
    "by_reference_or_name",
    "days_from_one",
    "iso_seconds",
    "joined",
    "mentions",
    "unknown_why",
    "whole",
]

NO_STEP: Final = (Step(float("inf")),)
"""The steps of a rule that only removes instances."""

_DURATION: Final = re.compile(
    r"P(?:(\d+(?:\.\d+)?)D)?(?:T(?:(\d+(?:\.\d+)?)H)?(?:(\d+(?:\.\d+)?)M)?(?:(\d+(?:\.\d+)?)S)?)?"
)
_DAYS: Final = re.compile(r"\d+")


def blocks(value: object, *path: str) -> list[Mapping[str, Any]]:
    """Return the nested blocks at ``path``: one block, or each block of a list."""
    found = at(value, *path) if path else value
    if isinstance(found, Mapping):
        return [found]
    return [v for v in found if isinstance(v, Mapping)] if isinstance(found, list) else []


def bounds(low: object, high: object) -> tuple[float, float] | None:
    """Return the fewest and the most instances, or None when they can't be a group's."""
    fewest, most = number(low), number(high)
    if fewest is None or most is None or not 0 <= fewest <= most or most <= 0:
        return None
    return fewest, most


def whole(value: object) -> int | None:
    """Return a whole number of one or more, or None."""
    found = number(value)
    return int(found) if found is not None and found >= 1 else None


def iso_seconds(value: object) -> float | None:
    """Read an ISO 8601 duration such as ``PT5M`` or ``P1D``; None when it is nothing or no time."""
    found = _DURATION.fullmatch(text(value) or "")
    if found is None:
        return None
    parts = zip(found.groups(), (86400.0, 3600.0, 60.0, 1.0), strict=True)
    return sum(float(n) * size for n, size in parts if n) or None


def days_from_one(field: str) -> str:
    """Return a cron day field that counts Sunday as 1 (EventBridge's) with Sunday as 0."""
    head, slash, every = field.partition("/")
    return _DAYS.sub(lambda m: str((int(m[0]) - 1) % 7), head) + slash + every


def mentions(value: object, address: str) -> bool:
    """Whether a value that is known only after deployment comes from ``address``."""
    if isinstance(value, Unknown):
        seen = [*value.reasons, value.text or ""]
        return any(re.search(rf"{re.escape(address)}(?![\w\-\[])", s) for s in seen)
    if isinstance(value, list):
        return any(mentions(v, address) for v in value)
    return isinstance(value, str) and mentions(Unknown.of(value), address)


def unknown_why(value: object) -> str | None:
    """Return why a value is not known, or None when it is."""
    return value.reason_text() if isinstance(value, Unknown) else None


def joined(
    base: Scaling,
    rules: Sequence[Scaling],
    plans: Iterable[Plan] = (),
    unread: Iterable[Unread] = (),
) -> Scaling | None:
    """Return one group's scaling from its rules.

    The first rule carries what belongs to the whole group. A group with no rule that can be used
    keeps its bounds and says why it does not move: another rule in its place would be a guess.

    Args:
        base: The group's bounds and name, for when no rule can be used.
        rules: The rules that can be used, the main one first.
        plans: Its changes by the clock.
        unread: What could not be used.
    """
    planned, missing = tuple(plans), tuple(dict.fromkeys(unread))
    moves = base.spot or base.warm_pool is not None or base.idle is not None
    if not rules and not planned and not missing and not moves:
        return None
    first = rules[0] if rules else replace(base, target=None, steps=())
    facts = [f for rule in rules for f in rule.facts]
    return replace(
        first,
        also=tuple(rules[1:]),
        plans=planned,
        unread=missing,
        facts=tuple(dict.fromkeys(facts)),
        warm_pool=base.warm_pool,
        spot=base.spot,
        idle=base.idle,
    )


def by_reference_or_name(
    address: str, links: Links, kind: str, attribute: str, names: Iterable[str | None]
) -> list[str]:
    """Return the resources of ``kind`` whose ``attribute`` points at ``address``.

    Code that writes the name out instead of a reference (often from a variable) is found by it.
    """
    found = set(links.users_of(address, kind))
    for name in names:
        if name:
            found.update(links.by_text(kind, attribute).get(name, ()))
    return sorted(a for a in found if links.graph.resources[a].type == kind)
