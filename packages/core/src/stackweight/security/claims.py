"""Hold what other tools say against the facts.

A finding or an attack path is a claim: somebody looked at a part of the picture. cloudg calls a
machine reachable when its firewall is open, also when the machine has no public address. A claim
about the internet reaching something is checked against the gates of that resource, and an attack
path step by step: the way in, each connection between two machines, and each right that depends on
a condition. Any other claim is passed on as it is and says that nobody checked it.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Final

from stackweight.security.cloudg import INTERNET
from stackweight.security.gates import Verdict as Door
from stackweight.security.inside import Inside
from stackweight.security.model import (
    LiveCloud,
    LiveFinding,
    LivePath,
    LiveResource,
    LiveStep,
    Verdict,
)
from stackweight.security.ports import NO_PORT, Ports

__all__ = ["CARDS", "Claims"]

type Judged = tuple[Verdict, str | None]

CARDS: Final = frozenset({"aws/ec2:network-interface", "azure/microsoft.network/networkinterfaces"})
"""Network cards: a way goes on from them to the machine."""

_REACHED: Final = frozenset(
    {
        *("CLOUDG-NET-001", "CLOUDG-NET-002"),
        *("internet-exposed-sensitive-asset", "internet-exposed-unexpected-asset"),
    }
)
"""cloudg's findings that say the internet reaches a resource."""

_A_PATH: Final = "CLOUDG-PATH-001"
_PORT: Final = re.compile(r"\((\d{1,5})\)")


class Claims:
    """The claims of one reading of the cloud.

    Args:
        live: The running cloud.
        doors: Whether the internet reaches each running resource, by its id.
        fronts: The ports on which a load balancer that is open gets through to a machine.
    """

    def __init__(
        self, live: LiveCloud, doors: Mapping[str, Door], fronts: Mapping[str, Ports]
    ) -> None:
        """Judge the paths first: some findings only repeat one."""
        self.doors = doors
        self.inside = Inside(live)
        self.resources = {r.id: r for r in live.resources}
        self.fronts = fronts
        self.passed = {r.id for r in live.resources if r.rules is not None or r.kind in CARDS}
        self.names = {r.id: r.name for r in live.resources}
        self.paths = {p.id: self._path(p) for p in live.paths}
        self.to: dict[str, list[Judged]] = {}
        for path in live.paths:
            if path.steps and path.steps[0].id == INTERNET:
                for step in path.steps[1:]:
                    self.to.setdefault(step.id, []).append(self.paths[path.id])

    def finding(self, claim: LiveFinding) -> Judged:
        """Return whether a finding holds, and why it does not."""
        if claim.resource is None:
            return "unchecked", None
        if claim.code == _A_PATH:
            return _best(self.to.get(claim.resource, []))
        if claim.code not in _REACHED:
            return "unchecked", None
        named = NO_PORT
        for port in _PORT.findall(claim.title):
            named |= Ports.of("tcp", port)
        return self._reached(claim.resource, named)

    def _reached(self, resource: str, ports: Ports) -> Judged:
        door = self.doors.get(resource)
        if door is None:
            return "unchecked", None
        open_, maybe = door.ports | self.fronts.get(resource, NO_PORT), door.maybe
        if ports:
            if ports & open_:
                return "holds", None
            if ports & maybe:
                return "unsettled", door.because
            if door.internet == "yes":
                return "refuted", f"only {open_.text()} gets through"
            return ("unsettled" if door.internet == "unknown" and not maybe else "refuted"), (
                door.because
            )
        if door.internet == "yes" or open_:
            return "holds", None
        return ("unsettled" if door.internet == "unknown" else "refuted"), door.because

    def _path(self, path: LivePath) -> Judged:
        if not path.steps or path.steps[0].id != INTERNET:
            return "unchecked", None
        here: list[LiveResource] | None = None
        walls: list[str] = []
        said: list[Judged] = []
        for step in path.steps[1:]:
            if not step.sure:
                said.append(
                    ("unsettled", f"the step to {step.name} is under a condition nobody checked")
                )
            if step.id in self.passed:
                walls += [step.id] if step.id in self.inside.firewalls else []
                continue
            target = self.resources.get(step.id)
            if here is None:
                said.append(self._enter(walls, step, last=step.id == path.steps[-1].id))
            elif walls and here and target is not None:
                said.append(self._go_on(here, walls, target))
            if said and said[-1][0] == "refuted":
                return said[-1]
            here, walls = [target] if target is not None else [], []
        order = ("unchecked", "unsettled", "holds")
        return min(said, key=lambda j: order.index(j[0]), default=("unchecked", None))

    def _enter(self, walls: Sequence[str], step: LiveStep, *, last: bool) -> Judged:
        """Judge how a way gets in from the outside.

        A second firewall on the way means that the first one is in front of something else, which
        is what the outside reaches; cloudg does not name it.
        """
        target = self.resources.get(step.id)
        first = next(iter(walls), None)
        if target is None or first is None or first in (target.groups or [first]):
            verdict, why = self._reached(step.id, NO_PORT)
            if why and not last:
                closed = "is closed" if verdict == "refuted" else "may be closed"
                why = f"the way in over {self.names.get(step.id, step.name)} {closed}: {why}"
            return verdict, why
        tries = []
        for one in self._behind(first):
            into = self._reached(one.id, NO_PORT)
            tries.append(into if into[0] != "holds" else self._go_on([one], walls[1:], target))
        if any(j[0] != "refuted" for j in tries):
            return _best(tries)
        return "refuted", f"the internet reaches nothing behind {self.names[first]}"

    def _go_on(
        self, here: Sequence[LiveResource], walls: Sequence[str], target: LiveResource
    ) -> Judged:
        """Judge a connection inside the network, with what is between two firewalls on the way."""
        if any(one.id == target.id for one in here):
            return "holds", None
        between = [w for w in walls if w not in (target.groups or ())]
        between = [w for w in between if not any(w in (one.groups or ()) for one in here)]
        both = [self.inside.connects(one, target) for one in here]
        if any(sure for sure, _ in both):
            return "holds", None
        if between:
            return "unsettled", f"what is between {here[0].name} and {target.name} was not read"
        if any(maybe for _, maybe in both):
            return "unsettled", f"whether {here[0].name} gets to {target.name} was not read"
        return "refuted", f"nothing lets {here[0].name} connect to {target.name}"

    def _behind(self, firewall: str) -> list[LiveResource]:
        return [
            r
            for r in self.resources.values()
            if firewall in (r.groups or ()) and r.kind not in CARDS
        ]


def _best(judged: Sequence[Judged]) -> Judged:
    """Return the judgement on several ways to one place: one that holds is enough."""
    order = ("holds", "unsettled", "unchecked", "refuted")
    return min(judged, key=lambda j: order.index(j[0]), default=("unchecked", None))
