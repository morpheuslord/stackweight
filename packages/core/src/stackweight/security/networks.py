"""What decides on AWS whether traffic gets to a resource, taken from cloudg's list.

cloudg reads routes, network ACLs, listeners and targets and writes them down with each resource.
Here they become plain facts about the resource's own subnets: :mod:`stackweight.security.gates`
works out from them what is open.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Final, Literal, Self

from stackweight.security.addresses import HALF, network
from stackweight.security.assets import Asset, port_span, protocol_word, text
from stackweight.security.model import LiveNetworkRule, LiveSubnet

__all__ = ["Networks"]

_DESTINATIONS: Final = ("DestinationCidrBlock", "DestinationIpv6CidrBlock")
_TCP: Final = frozenset({"HTTP", "HTTPS", "TCP", "TLS", "TCP_UDP", "TCP_QUIC"})
_UDP: Final = frozenset({"UDP", "TCP_UDP", "QUIC", "TCP_QUIC"})
_SUBNETS_OF: Final = ("subnet_id", "subnets", "subnet_ids")


def _objects(value: object) -> list[Mapping[str, Any]]:
    return [v for v in value if isinstance(v, Mapping)] if isinstance(value, list) else []


@dataclass(slots=True)
class Networks:
    """The subnets of an account, their routes and their rules.

    Attributes:
        subnets: The subnet of a short id such as ``subnet-0a1b``.
        tables: The route tables of a subnet or, for those without one, of the whole network.
        acls: The network ACL of a subnet.
        holding: The subnets that cloudg connects a resource to, by the resource's id.
        whole: Whether every route table was read, so that a subnet without one uses the main one.
    """

    subnets: dict[str, Asset] = field(default_factory=dict)
    tables: dict[str, Asset] = field(default_factory=dict)
    acls: dict[str, Asset] = field(default_factory=dict)
    holding: dict[str, list[str]] = field(default_factory=dict)
    instances: dict[str, Asset] = field(default_factory=dict)
    target_groups: dict[str, list[Asset]] = field(default_factory=dict)
    straight: dict[str, list[Asset]] = field(default_factory=dict)
    """The machines behind a load balancer that has no target groups."""

    whole: bool = True

    @classmethod
    def of(
        cls, assets: Iterable[Asset], links: Iterable[tuple[Asset, Asset, str]], *, whole: bool
    ) -> Self:
        """Index what is about networks. ``whole`` says that every route table was read."""
        out = cls(whole=whole)
        for asset in assets:
            short = asset.id.rpartition("/")[2]
            if asset.native == "ec2:subnet":
                out.subnets[short] = asset
            elif asset.native == "ec2:instance":
                out.instances[short] = asset
            elif asset.native == "ec2:route-table":
                for one in _objects(asset.metadata.get("associations")):
                    where = one.get("SubnetId")
                    if one.get("Main") is True:
                        where = asset.metadata.get("vpc_id")
                    out.tables.setdefault(str(where), asset)
            elif asset.native == "ec2:network-acl":
                for one in _objects(asset.metadata.get("associations")):
                    out.acls[str(one.get("SubnetId"))] = asset
        for source, target, kind in links:
            if source.native == "ec2:subnet" and kind == "CONTAINS":
                out.holding.setdefault(target.id, []).append(source.id)
            if target.native == "elasticloadbalancing:targetgroup" and kind.startswith("LOAD_"):
                out.target_groups.setdefault(source.id, []).append(target)
            if (
                source.native == "elasticloadbalancing:loadbalancer"
                and target.native == "ec2:instance"
                and kind == "LOAD_BALANCER_TARGET"
            ):
                out.straight.setdefault(source.id, []).append(target)
        return out

    # -- a resource --------------------------------------------------------------------------------

    def of_asset(self, asset: Asset) -> list[str]:
        """Return the subnets that a resource is in."""
        named: list[str] = []
        for name in _SUBNETS_OF:
            value = asset.metadata.get(name)
            named += [value] if isinstance(value, str) else value if isinstance(value, list) else []
        ids = [self.subnets[n].id for n in named if n in self.subnets]
        return sorted({*ids, *self.holding.get(asset.id, ())})

    def listens(self, asset: Asset) -> str | None:
        """Return the ports that a load balancer listens on, when cloudg says."""
        listed = asset.metadata.get("listeners")
        if asset.native != "elasticloadbalancing:loadbalancer" or not isinstance(listed, list):
            return None
        out = []
        for one in _objects(listed):
            port, protocol = one.get("port"), str(one.get("protocol")).upper()
            if not isinstance(port, int):
                continue
            out += [str(port)] if protocol in _TCP or protocol not in _UDP else []
            out += [f"udp {port}"] if protocol in _UDP else []
        return ", ".join(dict.fromkeys(out))[:512]

    def sends_to(self, asset: Asset) -> dict[str, str]:
        """Return the machines behind a load balancer, with the ports it reaches them on."""
        out: dict[str, str] = {}
        for group in self.target_groups.get(asset.id, ()):
            for one in _objects(group.metadata.get("targets")):
                machine, port = self.instances.get(str(one.get("id"))), one.get("port")
                if machine is not None and isinstance(port, int):
                    known = out.get(machine.id)
                    out[machine.id] = f"{known}, {port}" if known else str(port)
        rows = _objects(asset.metadata.get("listeners"))
        listed = {p for x in rows if (p := x.get("target_port"))}
        for machine in self.straight.get(asset.id, ()) if listed else ():
            out.setdefault(machine.id, ", ".join(str(p) for p in sorted(listed, key=str)))
        return out

    # -- a subnet ----------------------------------------------------------------------------------

    def facts(self) -> list[LiveSubnet]:
        """Return what decides about traffic, for each subnet."""
        return [
            LiveSubnet(
                id=asset.id,
                network=text(asset.metadata.get("vpc_id"), 100) or None,
                cidr=text(asset.metadata.get("cidr_block"), 100) or None,
                outside=self._outside(short, asset),
                inbound=self._rules(short, egress=False),
                outbound=self._rules(short, egress=True),
                blocked=_blocked(asset),
            )
            for short, asset in sorted(self.subnets.items())
        ]

    def _outside(self, short: str, asset: Asset) -> list[Literal["v4", "v6"]] | None:
        table = self.tables.get(short)
        if table is None and self.whole:
            table = self.tables.get(str(asset.metadata.get("vpc_id")))
        if table is None or not isinstance(table.metadata.get("routes"), list):
            return None
        four: list[tuple[ipaddress.IPv4Network, bool]] = []
        six: list[tuple[ipaddress.IPv6Network, bool]] = []
        for route in _objects(table.metadata["routes"]):
            gateway = str(route.get("GatewayId")).startswith("igw-")
            for name in _DESTINATIONS:
                where = network(text(route.get(name), 100))
                leaves = gateway and route.get("State") != "blackhole"
                if isinstance(where, ipaddress.IPv4Network):
                    four.append((where, leaves))
                elif where is not None:
                    six.append((where, leaves))
        out: list[Literal["v4", "v6"]] = ["v4"] if _sent_out(four) >= HALF["v4"] else []
        return [*out, "v6"] if _sent_out(six) >= HALF["v6"] else out

    def _rules(self, short: str, *, egress: bool) -> list[LiveNetworkRule] | None:
        acl = self.acls.get(short)
        entries = acl.metadata.get("entries") if acl is not None else None
        if not isinstance(entries, list):
            return None
        ordered = sorted(
            (e for e in _objects(entries) if bool(e.get("Egress")) is egress),
            key=lambda e: e["RuleNumber"] if isinstance(e.get("RuleNumber"), int) else 0,
        )
        out = []
        for entry in ordered:
            protocol = protocol_word(entry.get("Protocol"))
            span = entry.get("PortRange")
            span = span if isinstance(span, Mapping) else {}
            source = text(entry.get("CidrBlock") or entry.get("Ipv6CidrBlock"), 100)
            if source:
                out.append(
                    LiveNetworkRule(
                        allow=str(entry.get("RuleAction")).lower() == "allow",
                        source=source,
                        ports=port_span(span.get("From"), span.get("To"), protocol),
                        protocol=protocol,
                    )
                )
        return out


def _blocked(subnet: Asset) -> Literal["yes", "no", "unread"] | None:
    """Return whether Block Public Access stops what comes in, an exclusion counted."""
    if "internet_gateway_block_mode" not in subnet.metadata:
        return None
    mode = subnet.metadata["internet_gateway_block_mode"]
    if not isinstance(mode, str):
        return "unread"
    excluded = subnet.metadata.get("internet_gateway_exclusion") == "allow-bidirectional"
    return "no" if mode == "off" or excluded else "yes"


def _sent_out[N: (ipaddress.IPv4Network, ipaddress.IPv6Network)](
    routes: Sequence[tuple[N, bool]],
) -> int:
    """Return how many addresses the routes send to the internet gateway.

    The narrowest route that fits an address takes it, so a route has what is left of its range
    after the narrower ones inside it.
    """
    out = 0
    for where, leaves in routes:
        if leaves:
            inside = [n for n, _ in routes if n != where and n.subnet_of(where)]
            taken = sum(n.num_addresses for n in ipaddress.collapse_addresses(inside))
            out += where.num_addresses - taken
    return out
