"""Weigh what logs say with everything else.

A connection that a flow log shows as let in proves that a way was open at that moment. So it can
settle an answer that the settings leave open, and it can contradict one. The other way round it
proves nothing: that nobody was seen never closes a way.
"""

from __future__ import annotations

import functools
import operator
import re
from collections.abc import Iterable, Mapping
from datetime import datetime, timedelta
from typing import Final

from stackweight.security.code_rules import covers
from stackweight.security.model import Difference, LiveChange, LiveCloud, LiveRule, LiveVisits
from stackweight.security.ports import NO_PORT, Ports

__all__ = ["KEPT_DAYS", "Evidence", "moment"]

KEPT_DAYS: Final = 30
"""How long what logs said counts, in days."""

_FRESH: Final = timedelta(days=1)
"""How old the last connection may be for the way to count as open now."""

_WORD: Final = re.compile(r"[^a-z0-9]")


def moment(at: datetime) -> str:
    """Return a time as people write it: ``28 Dec 2026, 06:00 UTC``."""
    return f"{at.day} {at:%b %Y, %H:%M} UTC"


class Evidence:
    """What the logs say about the running resources.

    Args:
        live: The running cloud, with or without logs.
    """

    def __init__(self, live: LiveCloud) -> None:
        """Leave out what is too old to count."""
        self.logs = live.logs
        self.read_at = live.read_at
        since = live.read_at - timedelta(days=KEPT_DAYS)
        self.visits: dict[str, list[LiveVisits]] = {}
        self.changes: dict[str, list[LiveChange]] = {}
        for visit in live.logs.visits if live.logs is not None else ():
            if visit.last >= since:
                self.visits.setdefault(visit.resource, []).append(visit)
        for change in live.logs.changes if live.logs is not None else ():
            if change.at >= since:
                self.changes.setdefault(change.resource, []).append(change)

    def lately(self, resource: str) -> tuple[Ports, datetime | None]:
        """Return the ports that somebody outside got in on in the last day, and when last."""
        rows = [v for v in self.visits.get(resource, ()) if self.read_at - v.last <= _FRESH]
        ports = functools.reduce(operator.or_, (Ports.read(v.port) for v in rows), NO_PORT)
        return ports, max((v.last for v in rows), default=None)

    def came_in(self, resource: str, ports: Ports) -> bool:
        """Whether somebody outside got in on one of these ports in the days that count."""
        return any(Ports.read(v.port) & ports for v in self.visits.get(resource, ()))

    def said(self, resource: str, name: str, ports: str | None) -> str | None:
        """Say who got in on some ports of a resource; ``None`` when no log looked at it."""
        if self.logs is None:
            return None
        wanted = Ports.read(ports or "all")
        rows = [v for v in self.visits.get(resource, ()) if Ports.read(v.port) & wanted]
        if rows:
            most = max(v.sources for v in rows)
            few = "" if len(rows) == 1 else "at least "
            seen = functools.reduce(operator.or_, (Ports.read(v.port) for v in rows)).text()
            used = _count(sum(v.visits for v in rows), "connection")
            return (
                f"It was used: {used} from {few}"
                f"{_count(most, 'address')} on the internet got to {name} on port {seen}, the last "
                f"on {moment(max(v.last for v in rows))}."
            )
        span = self.logs.watched.get(resource)
        if span is None:
            return None
        return (
            f"The logs have no connection from the internet to {name} between {moment(span[0])} "
            f"and {moment(span[1])}."
        )

    def _author(self, found: Difference) -> LiveChange | None:
        """Return the last change that made a difference, when a log has it."""
        rows = [c for c in self.changes.get(found.id or "", ()) if _made(c, found)]
        return max(rows, key=lambda c: c.at, default=None)

    def authors(self, found: Iterable[Difference]) -> list[Difference]:
        """Return the differences with who made them, where a log says."""
        out = []
        for one in found:
            change = self._author(one)
            done = {"by": change.by, "at": change.at} if change is not None else {}
            out.append(one.model_copy(update=done))
        return out


_VERBS: Final[Mapping[str, tuple[str, ...]]] = {"opened": ("Authorize",), "closed": ("Revoke",)}


def _made(change: LiveChange, found: Difference) -> bool:
    """Whether a change is the kind that a difference comes from, on the same thing."""
    if found.kind in _VERBS:
        if not change.what.startswith(_VERBS[found.kind]) or found.source is None:
            return False
        ports = found.ports or "all"
        protocol = "udp" if ports.startswith("udp ") else "tcp"
        rule = LiveRule(
            source=found.source, kind="address", ports=ports.removeprefix("udp "), protocol=protocol
        )
        return any(covers(r, rule) for r in change.rules)
    if found.kind != "changed" or found.setting is None:
        return False
    if found.setting == "policy":
        return change.policy == found.running and change.what.startswith(("Attach", "Put"))
    name = _WORD.sub("", found.setting.lower())
    return any(_WORD.sub("", s.lower()).endswith(name) for s in change.settings)


def _count(number: int, word: str) -> str:
    plural = f"{word}es" if word.endswith("s") else f"{word}s"
    return f"{number:,} {word if number == 1 else plural}"
