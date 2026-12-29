"""Whether one running resource gets to another one inside the network, on AWS."""

from __future__ import annotations

import functools
import ipaddress
import operator
from collections.abc import Iterable, Sequence

from stackweight.security.addresses import network
from stackweight.security.gates import ranges_of
from stackweight.security.model import (
    LiveCloud,
    LiveNetworkRule,
    LiveResource,
    LiveRule,
    LiveSubnet,
)
from stackweight.security.ports import EVERY_PORT, NO_PORT, Ports, answered

__all__ = ["Inside"]

type _Net = ipaddress.IPv4Network | ipaddress.IPv6Network
type _Both = tuple[Ports, Ports]
"""The ports that are open, and those that may be."""

_MAYBE: _Both = NO_PORT, EVERY_PORT


class Inside:
    """The firewalls of an account and the rules of its subnets.

    Args:
        live: The running cloud.
    """

    def __init__(self, live: LiveCloud) -> None:
        """Index both by their id."""
        self.firewalls = {r.id: r.rules for r in live.resources if r.rules is not None}
        self.subnets = {s.id: s for s in live.subnets}

    def connects(self, who: LiveResource, target: LiveResource) -> _Both:
        """Return the ports on which a resource gets to another, and those where it may.

        A connection has to get through the firewalls of the target and the rules of the subnets of
        both. What ``who`` may send out by its own firewall is not looked at.
        """
        if who.groups is None or not target.groups:
            return _MAYBE
        rules = [r for g in target.groups for r in self.firewalls.get(g, ())]
        sure, maybe = self._let_in(rules, who)
        if any(g not in self.firewalls for g in target.groups):
            maybe = EVERY_PORT
        through, perhaps = self._subnets(who, target)
        return sure & through, (maybe & (through | perhaps)) | (sure & perhaps)

    def let_in(self, rules: Iterable[LiveRule], who: LiveResource) -> Ports:
        """Return the ports on which these rules let a resource in for sure."""
        return self._let_in(rules, who)[0]

    # -- firewalls -------------------------------------------------------------------------------

    def _let_in(self, rules: Iterable[LiveRule], who: LiveResource) -> _Both:
        """Say on which ports rules are for a resource, by its firewall or its private address."""
        near = (self.subnets.get(s) for s in who.subnets)
        inside = [n for s in near if s is not None and (n := network(s.cidr or "")) is not None]
        sure, maybe = NO_PORT, NO_PORT
        listed: list[tuple[_Net, Ports]] = []
        for rule in rules:
            ports = Ports.of(rule.protocol, rule.ports)
            if rule.source in (who.groups or ()):
                sure |= ports
            elif rule.kind == "address":
                wide = [network(r) for r in ranges_of(rule)]
                listed += [(w, ports) for w in wide if w is not None]
                # Nobody knows a list that was not read, nor the address of a resource without a
                # subnet, nor the public address that one shows to the outside.
                if not inside or any(w is None or (w.is_global and w.prefixlen) for w in wide):
                    maybe |= ports
        pieces = [p for i in inside for p in _pieces(i, (w for w, _ in listed))]
        found = [_joined(ports for w, ports in listed if _holds(w, p)) for p in pieces]
        sure |= functools.reduce(operator.and_, found) if found else NO_PORT
        return sure, (maybe | _joined(found)) - sure

    # -- the rules of the subnets ----------------------------------------------------------------

    def _subnets(self, who: LiveResource, target: LiveResource) -> _Both:
        """Lay the ways between all subnets of both over each other: one open way is enough."""
        starts = [self.subnets.get(s) for s in who.subnets] or [None]
        ends = [self.subnets.get(s) for s in target.subnets] or [None]
        ways = [_between(a, b) for a in starts for b in ends]
        sure, maybe = ways[0]
        for one, other in ways[1:]:
            maybe |= other | (sure - one) | (one - sure)
            sure &= one
        return sure, maybe - sure


def _between(start: LiveSubnet | None, end: LiveSubnet | None) -> _Both:
    if start is None or end is None:
        return _MAYBE
    if start.id == end.id:
        return EVERY_PORT, NO_PORT
    here, there = network(start.cidr or ""), network(end.cidr or "")
    lists = (start.outbound, end.inbound, end.outbound, start.inbound)
    if here is None or there is None or None in lists:
        return _MAYBE
    asks = _and(_decided(start.outbound, there), _decided(end.inbound, here))
    replies = _and(_decided(end.outbound, here), _decided(start.inbound, there))
    sure = answered(asks[0], replies[0])[0]
    maybe = _joined(answered(asks[0] | asks[1], replies[0] | replies[1]))
    joined = start.network is not None and start.network == end.network
    return (sure, maybe - sure) if joined else (NO_PORT, maybe)


def _and(one: _Both, two: _Both) -> _Both:
    sure = one[0] & two[0]
    return sure, ((one[0] | one[1]) & (two[0] | two[1])) - sure


def _decided(rules: Sequence[LiveNetworkRule] | None, other: _Net) -> _Both:
    """Return the ports that ordered rules let through for a subnet: the first that fits counts."""
    ranges = [(network(r.source), r) for r in rules or ()]
    found, maybe = [], NO_PORT
    for piece in _pieces(other, (w for w, _ in ranges if w is not None)):
        out, left = NO_PORT, EVERY_PORT
        for wide, rule in ranges:
            if wide is None or not _holds(wide, piece):
                continue
            ports = Ports.of(rule.protocol, rule.ports) & left
            if rule.some:
                maybe |= ports
                continue
            left -= ports
            out |= ports if rule.allow else NO_PORT
        found.append(out)
    sure = functools.reduce(operator.and_, found) - maybe
    return sure, (maybe | _joined(found)) - sure


def _pieces(whole: _Net, cuts: Iterable[_Net]) -> list[_Net]:
    """Cut a range so that each piece is all in or all out of each of the other ranges."""
    out = [whole]
    for cut in cuts:
        if _holds(whole, cut) and cut != whole:
            out = [
                p
                for one in out
                for p in (
                    [cut, *one.address_exclude(cut)]  # type: ignore[arg-type]
                    if _holds(one, cut) and one != cut
                    else [one]
                )
            ]
    return out


def _joined(ports: Iterable[Ports]) -> Ports:
    return functools.reduce(operator.or_, ports, NO_PORT)


def _holds(wide: _Net, narrow: _Net) -> bool:
    return isinstance(narrow, type(wide)) and narrow.subnet_of(wide)  # type: ignore[arg-type]
