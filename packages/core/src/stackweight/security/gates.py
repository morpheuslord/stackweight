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
    LiveDoor,
    LiveFilter,
    LiveNetworkRule,
    LiveResource,
    LiveRule,
    LiveSubnet,
    LiveWall,
)
from stackweight.security.ports import EVERY_PORT, NO_PORT, Ports, answered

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

_SETTLED: Final = frozenset({"azure", "gcp"})
"""Clouds whose ways in are part of what was read: what has none is nothing to connect to."""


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
    """A gate while it is worked with: the ports it lets in, and those it may let in.

    Attributes:
        stops: Why it stops a port that it does not let in, where there is more to say.
    """

    gate: Gate
    open: Ports
    maybe: Ports = NO_PORT
    stops: str | None = None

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
        found = self._found(item, said)
        return found if found is None or item.filter is None else _filtered(found, item.filter)

    def _found(self, item: LiveResource, said: bool | None) -> Verdict | None:
        provider = item.kind.partition("/")[0]
        if item.doors is not None:
            return _best([_by_door(d) for d in item.doors])
        if provider in _SETTLED or (provider == "kubernetes" and item.rules is not None):
            return None
        if provider == "kubernetes":
            return Verdict("unknown", "the way in is not worked out for a cluster yet")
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
                    *_block(facts),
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


def _by_door(door: LiveDoor) -> Verdict:
    """Return the answer for one way in. A setting without a port has nothing else on its way."""
    if door.name == "address" or door.walls or door.listens is not None:
        return _through(_row(door))
    gate = _told(door.name, door.address_note, door.address).gate
    answer: Answer = "unknown" if door.address is None else "yes" if door.address else "no"
    return Verdict(answer, door.address_note, gates=(gate,))


def _filtered(found: Verdict, own: LiveFilter) -> Verdict:
    """Put a web firewall in front of an answer.

    Only one that blocks what it does not know makes a difference: who gets in is in its rules.
    """
    if found.internet == "no":
        return found
    named = f"the web firewall {own.name}"
    if own.blocks:
        note = f"{named} lets in only what one of its rules allows, and those were not read"
        gate = Gate(name="filter", state="unknown", note=note)
        maybe = found.ports | found.maybe
        return Verdict("unknown", note, maybe=maybe, gates=(*found.gates, gate))
    note = f"{named} looks into every request and stops what its rules name"
    gate = Gate(name="filter", state="open", note=note)
    return dataclasses.replace(found, gates=(*found.gates, gate))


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
    """Return the address gate for IPv6."""
    if item.sixth_address is not None:
        note = f"it has {'an' if item.sixth_address else 'no'} IPv6 address"
        return _told("address", note, item.sixth_address)
    if address.gate.state == "closed" and item.kind not in _OWN_ADDRESSES:
        return address  # a private database or load balancer is private on both
    note = "whether it has an IPv6 address was not read"
    return _Way(Gate(name="address", state="unknown", note=note), NO_PORT, EVERY_PORT)


def _block(subnet: LiveSubnet | None) -> list[_Way]:
    """Return the block that a network can have on everything from its internet gateway."""
    if subnet is None or subnet.blocked in (None, "no"):
        return []
    if subnet.blocked == "unread":
        note = "whether its network blocks public access was not read"
        return [_told("network", note, None)]
    return [_told("network", "its network blocks everything that comes from the internet", False)]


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
    back = EVERY_PORT if subnet.outbound is None else _decided(subnet.outbound, family)
    sure, some = answered(into, back)
    mute = "the network rules of its subnet let no reply out"
    if into and not sure | some:
        return _Way(Gate(name="network", state="closed", note=mute), NO_PORT)
    stops = mute if into - sure - some else None
    into = sure | some
    shown = "every port" if into == EVERY_PORT else into.text()
    note = f"the network rules of its subnet let the internet in on {shown}"
    if not into:
        note = "the network rules of its subnet let nothing in from the internet"
    if some:
        note = f"{note}, and may drop some replies"
    gate = Gate(
        name="network",
        state="unknown" if some else "open" if into else "closed",
        ports=into.text() or None,
        note=note,
    )
    return _Way(gate, sure, some, stops)


def _row(door: LiveDoor) -> list[_Way]:
    """Return the gates of a way in that is written down with its resource."""
    row = [_told(door.name, door.address_note, door.address)]
    if door.route_note is not None:
        row.append(_told("route", door.route_note, door.route))
    row += [_wall(w, door.family) for w in door.walls]
    if door.listens is not None:
        row.append(_listens(door.listens))
    elif door.listens_note is not None:
        row.append(_told("listens", door.listens_note, None))
    return row


def _told(name: str, note: str, is_open: bool | None) -> _Way:
    state = "unknown" if is_open is None else "open" if is_open else "closed"
    gate = Gate.model_validate({"name": name, "state": state, "note": note})
    return _Way(
        gate, EVERY_PORT if is_open else NO_PORT, EVERY_PORT if is_open is None else NO_PORT
    )


def _wall(wall: LiveWall, family: Family) -> _Way:
    """Return what a list of rules lets in from the internet, and what it may let in."""
    if wall.rules is None:
        gate = Gate(name=wall.name, state="unknown", note=f"{wall.what} was not read")
        return _Way(gate, NO_PORT, EVERY_PORT)
    sure = _decided([r for r in wall.rules if not (r.some and r.allow)], family)
    maybe = _decided([r for r in wall.rules if not (r.some and not r.allow)], family) - sure
    if sure:
        shown = "every port" if sure == EVERY_PORT else sure.text()
        note = f"{wall.what} lets anyone in on {shown}"
    elif maybe:
        note = (
            f"{wall.what} lets anyone in on {maybe.text()} for some machines, and whether this is "
            "one of them was not read"
        )
    else:
        note = f"{wall.what} lets nobody in from the internet"
    gate = Gate(
        name=wall.name,
        state="open" if sure else "unknown" if maybe else "closed",
        ports=sure.text() or None,
        note=note,
    )
    return _Way(gate, sure, maybe)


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
        told = next((way for way in row if way.gate.name == name), None)
        if others and told is not None:
            return told.stops or words.format(others.text())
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
