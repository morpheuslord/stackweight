"""Hold what other tools say against the facts.

A finding or an attack path is a claim: somebody looked at a part of the picture. cloudg calls a
machine reachable when its firewall is open, also when the machine has no public address. A claim
about the internet reaching something is checked against the gates of that resource; any other
claim is passed on as it is and says that nobody checked it.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import Final

from stackweight.security.cloudg import INTERNET
from stackweight.security.gates import Verdict as Door
from stackweight.security.model import LiveCloud, LiveFinding, LivePath, Verdict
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
        entry = next((s for s in path.steps[1:] if s.id not in self.passed), None)
        if entry is None:
            return "unchecked", None
        verdict, why = self._reached(entry.id, NO_PORT)
        if why and entry.id != path.steps[-1].id:
            name = self.names.get(entry.id, entry.name)
            closed = "is closed" if verdict == "refuted" else "may be closed"
            why = f"the way in over {name} {closed}: {why}"
        return verdict, why


def _best(judged: Sequence[Judged]) -> Judged:
    """Return the judgement on several ways to one place: one that holds is enough."""
    order = ("holds", "unsettled", "unchecked", "refuted")
    return min(judged, key=lambda j: order.index(j[0]), default=("unchecked", None))
