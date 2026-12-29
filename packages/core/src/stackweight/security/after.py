"""What a fix changes for the rest of the stack: who loses the way in when a rule goes away.

A rule for everybody lets the stack's own machines in as well. Sometimes that is how the
application works: somebody opened the database because a service could not get to it. Whoever takes
the rule out has to know that first.
"""

from __future__ import annotations

import functools
import ipaddress
import operator
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from typing import Final

from stackweight.access.permissions import COMPUTE_TYPES
from stackweight.models.graph import EdgeKind
from stackweight.security.addresses import network
from stackweight.security.code_rules import code_rules
from stackweight.security.drift import Sides
from stackweight.security.gates import ranges_of
from stackweight.security.model import Difference, LiveResource, LiveRule
from stackweight.security.ports import NO_PORT, Ports

__all__ = ["After", "User"]

_PASSES_ON: Final = frozenset(
    {
        *("aws_ecs_task_definition", "aws_launch_template", "aws_launch_configuration"),
        *("aws_ssm_parameter", "aws_secretsmanager_secret", "aws_secretsmanager_secret_version"),
        *("aws_lambda_alias", "aws_rds_cluster", "aws_rds_cluster_instance"),
        "aws_elasticache_replication_group",
    }
)
"""What holds the address of something for the service that uses it."""

_PORTS: Final = {
    "aws_db_instance": ("port", {"mysql": 3306, "maria": 3306, "postgres": 5432}),
    "aws_rds_cluster": ("port", {"aurora-postgresql": 5432, "aurora": 3306}),
    "aws_elasticache_cluster": ("port", {"redis": 6379, "valkey": 6379, "memcached": 11211}),
    "aws_elasticache_replication_group": ("port", {"": 6379}),
    "aws_redshift_cluster": ("port", {"": 5439}),
    "aws_efs_file_system": ("port", {"": 2049}),
}
"""Where a store says its port, and the usual one for an engine that starts with these letters."""


@dataclass(frozen=True, slots=True)
class User:
    """A resource of the stack that connects to another one through a firewall.

    Attributes:
        address: Who connects.
        target: To what.
        lost: The ports it needs and loses with the rules that go away.
        sure: Whether everything was read that decides it.
        ruled: Whether the code has a rule of its own for it.
    """

    address: str
    target: str
    lost: Ports
    sure: bool = True
    ruled: bool = False


class After:
    """The stack's own connections, before and after a rule is taken out.

    Args:
        sides: The code and the running cloud.
    """

    def __init__(self, sides: Sides) -> None:
        """Index the rules of both."""
        self.sides = sides
        self.known = sides.matches.by_id
        self.firewalls = {r.id: r.rules for r in sides.live.resources if r.rules is not None}
        self.cidrs = {s.id: network(s.cidr or "") for s in sides.live.subnets}
        self.rules = code_rules(sides.reader)

    def without(self, opened: Sequence[Difference]) -> list[User]:
        """Return who of the stack connects through a firewall, and what each one loses.

        Args:
            opened: The rules that go away: all of one firewall.
        """
        firewall = opened[0].id or ""
        gone = functools.reduce(operator.or_, (Ports.read(d.ports or "all") for d in opened))
        kept = [r for r in self.firewalls.get(firewall, ()) if not self._is_one_of(r, opened)]
        out = []
        for item in self.sides.live.resources:
            target = self.known.get(item.id)
            if target is None or firewall not in (item.groups or ()):
                continue
            others = [g for g in item.groups or () if g != firewall]
            left = [*kept, *(r for g in others for r in self.firewalls.get(g, ()))]
            read = all(g in self.firewalls for g in others)
            ruled = self._ruled(firewall)
            needs = self._named(target) | self._fronts(item) | ruled
            for user, need in sorted(needs.items()):
                who = self.sides.matches.live(user)
                if user == target:
                    continue
                still = self._still(left, who) if who is not None else NO_PORT
                lost = (gone if need is None else gone & need) - still
                sure = read and need is not None and who is not None and who.groups is not None
                out.append(User(user, target, lost, sure=sure, ruled=user in ruled))
        return out

    def _is_one_of(self, rule: LiveRule, opened: Iterable[Difference]) -> bool:
        ports = rule.ports if rule.protocol != "udp" else f"udp {rule.ports}"
        source = self.known.get(rule.source, rule.source)
        return any(d.source == source and d.ports == ports for d in opened)

    def _still(self, left: Iterable[LiveRule], who: LiveResource) -> Ports:
        """Return the ports on which the rules that stay let a resource in."""
        out = NO_PORT
        for rule in left:
            if self._fits(rule, who):
                out |= Ports.of(rule.protocol, rule.ports)
        return out

    def _fits(self, rule: LiveRule, who: LiveResource) -> bool:
        """Whether a rule lets a resource in by its private address or by its firewall."""
        if rule.source in (who.groups or ()):
            return True
        inside = [n for s in who.subnets if (n := self.cidrs.get(s)) is not None]
        wide = [n for r in ranges_of(rule) if (n := network(r)) is not None]
        return bool(inside) and all(any(_holds(w, i) for w in wide) for i in inside)

    def _serves(self, address: str) -> Ports | None:
        """Return the port that a store answers on; nobody knows it for anything else."""
        resource = self.sides.reader.graph.resources[address]
        if resource.type not in _PORTS:
            return None
        name, usual = _PORTS[resource.type]
        port = self.sides.reader.known(resource, name)
        if isinstance(port, int):
            return Ports.read(str(port))
        engine = str(self.sides.reader.known(resource, "engine") or "")
        found = next((p for e, p in usual.items() if engine.startswith(e)), None)
        return None if found is None else Ports.read(str(found))

    # -- who connects, and on which ports --------------------------------------------------------

    def _fronts(self, item: LiveResource) -> dict[str, Ports | None]:
        """Return the load balancers that send traffic to a machine."""
        return {
            self.known[one.id]: Ports.read(one.sends_to[item.id])
            for one in self.sides.live.resources
            if one.id in self.known and item.id in one.sends_to
        }

    def _ruled(self, firewall: str) -> dict[str, Ports | None]:
        """Return who the code lets in by its firewall."""
        code = self.rules.get(self.known.get(firewall, ""))
        out: dict[str, Ports | None] = {}
        for one in self.sides.live.resources:
            groups = {self.known.get(g) for g in one.groups or ()}
            ports = [
                Ports.of(r.protocol, r.ports)
                for r in (code.rules if code is not None else ())
                if r.kind == "group" and r.source in groups
            ]
            if ports and one.id in self.known:
                out[self.known[one.id]] = functools.reduce(operator.or_, ports)
        return out

    def _named(self, target: str) -> dict[str, Ports | None]:
        """Return the services whose settings hold the address of a resource."""
        return dict.fromkeys(self._users(target), self._serves(target))

    def _users(self, target: str) -> Iterator[str]:
        reader, seen, waiting = self.sides.reader, {target}, [target]
        while waiting:
            now = waiting.pop()
            for one in reader.referrers(now):
                if one.address in seen:
                    continue
                seen.add(one.address)
                if one.type in COMPUTE_TYPES:
                    yield one.address
                elif one.type in _PASSES_ON:
                    waiting.append(one.address)
        for edge in reader.graph.edges:
            if edge.kind is EdgeKind.DATA_FLOW and edge.target == target:
                yield edge.source


def _holds(
    wide: ipaddress.IPv4Network | ipaddress.IPv6Network,
    narrow: ipaddress.IPv4Network | ipaddress.IPv6Network,
) -> bool:
    return isinstance(narrow, type(wide)) and narrow.subnet_of(wide)  # type: ignore[arg-type]
