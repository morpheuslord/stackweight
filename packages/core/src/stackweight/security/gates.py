"""Work out whether the internet reaches a resource, from everything that stands in its way.

On AWS five things have to be open at the same time: the resource needs a public address, its
subnet a route to the internet, and both the subnet's rules and the firewall have to let the same
port in; a load balancer has to listen on it as well. Each is a gate, and each has three answers:

- one closed gate closes the way, whatever the others say;
- without a closed gate, one that was not read leaves the answer open: it is ``unknown`` and never
  ``closed``;
- only when every gate is open is the resource open, on the ports that get through all of them.

IPv4 and IPv6, and each subnet of a resource, are ways of their own: one that is open is enough.
"""

from __future__ import annotations

import dataclasses
import ipaddress
import itertools
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal

from stackweight.security.addresses import HALF, Family, network
from stackweight.security.model import (
    Gate,
    LiveCloud,
    LiveNetworkRule,
    LiveResource,
    LiveRule,
    LiveSubnet,
)
from stackweight.security.ports import EPHEMERAL, EVERY_PORT, NO_PORT, Ports

__all__ = ["Answer", "Doors", "Verdict", "from_anyone", "ranges_of"]

type Answer = Literal["yes", "no", "unknown"]

_IN_A_NETWORK: Final = frozenset(
    {
        *("aws/ec2:instance", "aws/rds:db", "aws/rds:cluster", "aws/redshift:cluster"),
        *("aws/elasticloadbalancing:loadbalancer", "aws/ecs:service", "aws/mq:broker"),
        *("aws/elasticache:cluster", "aws/elasticache:replicationgroup", "aws/memorydb:cluster"),
        *("aws/elasticfilesystem:file-system", "aws/kafka:cluster"),
    }
)
"""What sits in a subnet, behind a firewall."""

_BY_SETTING: Final[Mapping[str, tuple[str, str, str | None]]] = {
    "aws/s3:": (
        "its policy or its access list lets everyone in",
        "its policy lets nobody outside in",
        None,
    ),
    "aws/sqs:": ("its policy lets everyone in", "its policy lets nobody outside in", None),
    "aws/sns:": ("its policy lets everyone in", "its policy lets nobody outside in", None),
    "aws/ecr:repository": (
        "its policy lets everyone in",
        "its policy lets nobody outside in",
        None,
    ),
    "aws/lambda:function": (
        "anyone may call it, by its web address or by its policy",
        "nobody outside may call it",
        None,
    ),
    "aws/apigateway:restapis": ("it has a public address", "it is private", "443"),
    "aws/apigateway:apis": ("it has a public address", "it has no address of its own", "443"),
    "aws/cloudfront:distribution": ("it is a public web address", "it is switched off", "80, 443"),
    "aws/eks:cluster": (
        "its control plane is open to every address",
        "its control plane is not open to every address",
        "443",
    ),
}
"""What has no firewall of its own: one setting decides, and cloudg reads it. For each kind what it
means when that is open, what it means when it is closed, and the ports."""

_BALANCER: Final = "aws/elasticloadbalancing:loadbalancer"

_OWN_ADDRESSES: Final = frozenset({"aws/ec2:instance", "aws/ecs:service"})
"""What can have a public IPv6 address without a public IPv4 one."""

_PROVIDERS: Final = {"azure": "Azure", "gcp": "Google Cloud", "kubernetes": "a cluster"}


_STOPS: Final = {
    "listens": "it does not listen on {}, which its firewall lets in",
    "network": "the network rules of its subnet stop {}",
    "firewall": "its firewall stops {}",
}


@dataclass(frozen=True, slots=True)
class Verdict:
    """Whether the internet reaches a resource, with what the answer rests on."""

    internet: Answer
    because: str
    ports: Ports = NO_PORT
    maybe: Ports = NO_PORT
    gates: tuple[Gate, ...] = ()


@dataclass(frozen=True, slots=True)
class _Way:
    """A gate while it is worked with: the ports it lets in, and those it may let in."""

    gate: Gate
    open: Ports
    maybe: Ports = NO_PORT

    @property
    def possible(self) -> Ports:
        return self.open | self.maybe


# -- who a rule is for --------------------------------------------------------------------------


def _size(networks: Iterable[ipaddress.IPv4Network | ipaddress.IPv6Network], family: Family) -> int:
    if family == "v4":
        own = [n for n in networks if isinstance(n, ipaddress.IPv4Network)]
        return sum(n.num_addresses for n in ipaddress.collapse_addresses(own))
    six = [n for n in networks if isinstance(n, ipaddress.IPv6Network)]
    return sum(n.num_addresses for n in ipaddress.collapse_addresses(six))


def ranges_of(rule: LiveRule) -> tuple[str, ...]:
    """Return the address ranges that a rule lets in: its own, or those of the list it names."""
    return (rule.source,) if rule.ranges is None else rule.ranges


def _unread_list(rule: LiveRule) -> bool:
    """Whether a rule names a list of addresses that was not read. AWS's own lists never are."""
    return rule.source.startswith("pl-") and rule.ranges is None


def from_anyone(rules: Iterable[LiveRule], family: Family = "v4") -> Ports:
    """Return the ports that rules open to the internet, looking at them together."""
    listed = [
        (n, Ports.of(r.protocol, r.ports)) for r in rules for s in ranges_of(r) if (n := network(s))
    ]
    out = NO_PORT
    for piece in _pieces(p for _, p in listed):
        if _size((n for n, ports in listed if not piece - ports), family) >= HALF[family]:
            out |= piece
    return out


def _pieces(sets: Iterable[Ports]) -> list[Ports]:
    """Cut the ports of all rules into pieces that every rule has whole or not at all."""
    spans = {s for ports in sets for s in ports.spans}
    out = []
    for protocol in ("tcp", "udp"):
        cuts = {e for p, low, high in spans if p == protocol for e in (low, high + 1)}
        edges = sorted(cuts)
        out += [Ports(((protocol, low, after - 1),)) for low, after in itertools.pairwise(edges)]
    return out


# -- the gates -----------------------------------------------------------------------------------


class Doors:
    """The way in to every running resource.

    Args:
        live: The running cloud.
    """

    def __init__(self, live: LiveCloud) -> None:
        """Index the firewalls and the subnets."""
        self.firewalls = {r.id: r for r in live.resources if r.rules is not None}
        self.subnets = {s.id: s for s in live.subnets}
        self.resources = {r.id: r for r in live.resources}

    def verdict(self, item: LiveResource, said: bool | None = None) -> Verdict | None:
        """Return whether the internet reaches a resource straight.

        ``None`` is for what nobody connects to, such as a network or a role.

        Args:
            item: The running resource.
            said: Whether the code gives it a public address; only asked when the running cloud
                does not say.
        """
        provider = item.kind.partition("/")[0]
        if provider in _PROVIDERS:
            if item.rules is not None:
                return None
            where = _PROVIDERS[provider]
            return Verdict("unknown", f"the way in is not worked out for {where} yet")
        if item.kind in _BY_SETTING:
            return _by_setting(item)
        if item.kind == "aws/es:domain":
            return self._search_domain(item, said)
        return self._in_anetwork(item, said) if item.kind in _IN_A_NETWORK else None

    def _search_domain(self, item: LiveResource, said: bool | None) -> Verdict:
        if not item.exposed:
            closed = item.model_copy(update={"public_address": False})
            return self._in_anetwork(closed, said)
        note = "it has a public address, and who its access policy lets in was not weighed"
        gate = Gate(name="setting", state="unknown", ports="443", note=note)
        return Verdict("unknown", note, maybe=Ports.read("443"), gates=(gate,))

    def _in_anetwork(self, item: LiveResource, said: bool | None) -> Verdict:
        address = _address(item, said)
        tries = []
        families: tuple[Family, ...] = ("v4", "v6")
        for family in families:
            firewall = self._firewall(item, family)
            if family == "v6" and not firewall.possible:
                continue  # as good as nobody has rules for IPv6
            for subnet in item.subnets or [""]:
                facts = self.subnets.get(subnet)
                row = [
                    address if family == "v4" else _sixth(address, item),
                    _route(facts, family),
                    _rules(facts, family),
                    firewall,
                ]
                if item.listens is not None:
                    row.append(_listens(item.listens))
                tries.append(_through(row))
        best = _best(tries)
        if item.listens is None and item.kind == _BALANCER and best.internet == "yes":
            return dataclasses.replace(
                best, because=f"{best.because}; which ports it listens on was not read"
            )
        return best

    def _firewall(self, item: LiveResource, family: Family) -> _Way:
        if item.groups is None:
            note = "which firewalls are in front of it was not read"
            return _Way(Gate(name="firewall", state="unknown", note=note), NO_PORT, EVERY_PORT)
        if not item.groups:
            note = "no firewall is in front of it"
            return _Way(Gate(name="firewall", state="open", ports="all", note=note), EVERY_PORT)
        found = [self.firewalls[g] for g in item.groups if g in self.firewalls]
        unread = [g.rpartition("/")[2] for g in item.groups if g not in self.firewalls]
        rules = [r for f in found for r in f.rules or []]
        opened = from_anyone(rules, family)
        names = ", ".join(f.name for f in found)
        maybe = EVERY_PORT if unread else NO_PORT
        for rule in rules:
            maybe |= Ports.of(rule.protocol, rule.ports) if _unread_list(rule) else NO_PORT
        maybe -= opened
        if opened:
            note = f"its firewall ({names}) lets anyone in on {opened.text()}"
        elif unread:
            note = f"its firewall ({', '.join(unread)}) was not read"
        elif maybe:
            note = (
                f"its firewall ({names}) lets a list of addresses in on {maybe.text()}, and who is "
                "on that list was not read"
            )
        else:
            note = f"its firewall ({names}) lets nobody in from the internet"
        state: Literal["open", "closed", "unknown"] = (
            "open" if opened else "unknown" if maybe else "closed"
        )
        gate = Gate(name="firewall", state=state, ports=opened.text() or None, note=note)
        return _Way(gate, opened, maybe)

    def behind(self, item: LiveResource) -> dict[str, Ports]:
        """Return the load balancers that get through to a machine, with the ports."""
        out = {}
        for front in self.resources.values():
            wanted = front.sends_to.get(item.id)
            if wanted is None or item.groups is None:
                continue
            inside = [n for s in front.subnets if (n := _range(self.subnets.get(s))) is not None]
            let = NO_PORT
            for group in item.groups:
                for rule in (self.firewalls[group].rules or []) if group in self.firewalls else []:
                    wide = any(_covers(s, inside) for s in ranges_of(rule))
                    if wide or rule.source in (front.groups or ()):
                        let |= Ports.of(rule.protocol, rule.ports)
            ports = Ports.read(wanted) & let
            if ports:
                out[front.id] = ports
        return out


def _by_setting(item: LiveResource) -> Verdict:
    yes, no, ports = _BY_SETTING[item.kind]
    note = yes if item.exposed else no
    gate = Gate(
        name="setting",
        state="open" if item.exposed else "closed",
        ports=ports if item.exposed else None,
        note=note,
        source="cloudg",
    )
    if item.exposed:
        return Verdict("yes", note, ports=Ports.read(ports) if ports else NO_PORT, gates=(gate,))
    return Verdict("no", note, gates=(gate,))


def _address(item: LiveResource, said: bool | None) -> _Way:
    has, source = item.public_address, "live"
    if has is None and said is not None:
        has, source = said, "code"
    tail = ", as the code says" if source == "code" else ""
    if has is None:
        note = "whether it has a public address was not read"
        return _Way(Gate(name="address", state="unknown", note=note), NO_PORT, EVERY_PORT)
    gate = Gate.model_validate(
        {
            "name": "address",
            "state": "open" if has else "closed",
            "note": f"it has {'a' if has else 'no'} public address{tail}",
            "source": source,
        }
    )
    return _Way(gate, EVERY_PORT if has else NO_PORT)


def _sixth(address: _Way, item: LiveResource) -> _Way:
    """Return the address gate for IPv6. cloudg does not say which machine has such an address."""
    if address.gate.state == "closed" and item.kind not in _OWN_ADDRESSES:
        return address  # a private database or load balancer is private on both
    note = "whether it has an IPv6 address was not read"
    return _Way(Gate(name="address", state="unknown", note=note), NO_PORT, EVERY_PORT)


def _route(subnet: LiveSubnet | None, family: Family) -> _Way:
    if subnet is None or subnet.outside is None:
        note = (
            "which subnet it is in was not read"
            if subnet is None
            else "the routes of its subnet were not read"
        )
        return _Way(Gate(name="route", state="unknown", note=note), NO_PORT, EVERY_PORT)
    if family in subnet.outside:
        note = "its subnet has a route to the internet"
        return _Way(Gate(name="route", state="open", note=note), EVERY_PORT)
    note = "its subnet has no route to the internet"
    return _Way(Gate(name="route", state="closed", note=note), NO_PORT)


def _decided(rules: Sequence[LiveNetworkRule], family: Family) -> Ports:
    """Return the ports that ordered rules let in for the internet: the first that fits counts."""
    out, left = NO_PORT, EVERY_PORT
    for n, rule in enumerate(rules):
        # Neighbours with the same answer can be the internet in pieces.
        alike: list[LiveRule] = []
        for other in rules[: n + 1]:
            if other.allow is not rule.allow:
                alike = []
                continue
            alike.append(
                LiveRule(
                    source=other.source, kind="address", ports=other.ports, protocol=other.protocol
                )
            )
        fits = from_anyone(alike, family) & left
        left -= fits
        if rule.allow:
            out |= fits
    return out


def _rules(subnet: LiveSubnet | None, family: Family) -> _Way:
    if subnet is None or subnet.inbound is None:
        note = "the network rules of its subnet were not read"
        return _Way(Gate(name="network", state="unknown", note=note), NO_PORT, EVERY_PORT)
    into = _decided(subnet.inbound, family)
    back = EPHEMERAL if subnet.outbound is None else _decided(subnet.outbound, family) & EPHEMERAL
    if into and not back:
        note = "the network rules of its subnet let no reply out"
        return _Way(Gate(name="network", state="closed", note=note), NO_PORT)
    shown = "every port" if into == EVERY_PORT else into.text()
    note = f"the network rules of its subnet let the internet in on {shown}"
    if not into:
        note = "the network rules of its subnet let nothing in from the internet"
    if into and back != EPHEMERAL:
        note = f"{note}, and may drop some replies"
        gate = Gate(name="network", state="unknown", ports=into.text(), note=note)
        return _Way(gate, NO_PORT, into)
    gate = Gate(
        name="network", state="open" if into else "closed", ports=into.text() or None, note=note
    )
    return _Way(gate, into)


def _listens(text: str) -> _Way:
    ports = Ports.read(text) if text else NO_PORT
    note = f"it listens on {text}" if text else "it listens on no port"
    gate = Gate(name="listens", state="open" if ports else "closed", ports=text or None, note=note)
    return _Way(gate, ports)


# -- together ------------------------------------------------------------------------------------


def _through(row: Sequence[_Way]) -> Verdict:
    """Lay the gates of one way over each other."""
    sure, possible = EVERY_PORT, EVERY_PORT
    for way in row:
        sure &= way.open
        possible &= way.possible
    gates = tuple(w.gate for w in row)
    if sure:
        return Verdict("yes", _reasons(gates, "open"), sure, possible - sure, gates)
    if possible:
        return Verdict("unknown", _reasons(gates, "unknown"), NO_PORT, possible, gates)
    if any(g.state == "closed" for g in gates):
        return Verdict("no", _reasons(gates, "closed"), gates=gates)
    return Verdict("no", _stopped(row), gates=gates)


def _stopped(row: Sequence[_Way]) -> str:
    """Return which gate stops the ports that all the others let through."""
    for name, words in _STOPS.items():
        others = EVERY_PORT
        for way in row:
            others &= way.possible if way.gate.name != name else EVERY_PORT
        if others and any(way.gate.name == name for way in row):
            return words.format(others.text())
    return "no port gets through its firewall, the network rules of its subnet and its listeners"


def _reasons(gates: Iterable[Gate], state: str) -> str:
    """Return what makes the answer: every gate for ``open``, else the first that decides."""
    found = [g.note for g in gates if g.state == state]
    if state != "open":
        return found[0]
    telling = [g.note for g in gates if g.name in ("address", "firewall", "listens")]
    return ", ".join(telling[:-1]) + (" and " if len(telling) > 1 else "") + telling[-1]


def _best(tries: Sequence[Verdict]) -> Verdict:
    """Return the way that gets the furthest, with the ports of every way that is as open."""
    order = {"yes": 0, "unknown": 1, "no": 2}
    first = min(tries, key=lambda v: (order[v.internet], sum(g.state == "closed" for g in v.gates)))
    ports = maybe = NO_PORT
    for one in tries:
        ports |= one.ports
        maybe |= one.maybe
    return Verdict(first.internet, first.because, ports, maybe - ports, first.gates)


def _range(
    subnet: LiveSubnet | None,
) -> ipaddress.IPv4Network | ipaddress.IPv6Network | None:
    return network(subnet.cidr) if subnet is not None and subnet.cidr else None


def _covers(source: str, inside: Sequence[ipaddress.IPv4Network | ipaddress.IPv6Network]) -> bool:
    """Whether a rule's range has the addresses of a load balancer in it."""
    wide = network(source)
    if wide is None:
        return False
    return any(
        isinstance(n, type(wide)) and n.subnet_of(wide)  # type: ignore[arg-type]
        for n in inside
    )
