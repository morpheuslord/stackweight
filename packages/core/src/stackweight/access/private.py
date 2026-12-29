"""List the ways in that are not open to the internet: Twingate, Tailscale and tunnels.

A connector or client inside the network opens the connection outwards, so no firewall rule
shows that people get in through it. What the service's own resources say is listed here: who
may use the way in, what it leads to, and which resource of the stack that is.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Iterator, Mapping
from typing import Any, Final

from stackweight.access.model import PrivateWay
from stackweight.access.reader import GraphReader, blocks, strings
from stackweight.graph.access_accounts import CLIENT
from stackweight.graph.hujson import read_hujson
from stackweight.models.resource import Resource
from stackweight.private_access import CLIENTS, AccessService

__all__ = ["private_ways"]

_TWINGATE: Final = (
    *("twingate_resource", "twingate_ssh_resource", "twingate_kubernetes_resource"),
    *("twingate_postgresql_resource", "twingate_web_app_resource"),
)
_NETWORKS: Final = {
    "aws_vpc": "cidr_block",
    "aws_subnet": "cidr_block",
    "azurerm_virtual_network": "address_space",
    "azurerm_subnet": "address_prefixes",
    "google_compute_subnetwork": "ip_cidr_range",
}
_ADDRESSES: Final = (
    *("private_ip", "private_dns", "dns_name", "address", "endpoint", "private_ip_address"),
    *("fqdn", "network_ip", "ip_address"),
)
_ANY: Final = "any address in the network"
_HOLDERS: Final = {
    "aws_ecs_task_definition": ("aws_ecs_service",),
    "aws_launch_template": ("aws_autoscaling_group", "aws_instance"),
}
"""What runs with the settings that another resource holds."""


def private_ways(reader: GraphReader) -> list[PrivateWay]:
    """Return every private way in that the stack declares, in address order per service."""
    clients = _clients(reader)
    ways = [
        *_twingate(reader, clients.get("twingate", [])),
        *_tailscale(reader, clients.get("tailscale", [])),
        *_tunnels(reader, clients.get("cloudflare", [])),
    ]
    told = {way.service for way in ways}
    for service, machines in clients.items():
        if service not in told:
            note = f"the code runs a {CLIENTS[service]}, but not who it lets in or what they reach"
            ways.append(
                PrivateWay(service=service, address=machines[0], runs_on=machines, note=note)
            )
    return ways


def _clients(reader: GraphReader) -> dict[AccessService, list[str]]:
    """Return what runs the program of each service."""
    names = {label: service for service, label in CLIENTS.items()}
    out: dict[AccessService, list[str]] = {}
    for resource in reader.graph.resources.values():
        value = resource.attributes.get(CLIENT)
        if value is None or resource.derived_from is not None:
            continue
        holders = [
            r.address
            for r in reader.referrers(resource.address, *_HOLDERS.get(resource.type, ("",)))
        ]
        out.setdefault(names[str(value.value)], []).extend(holders or [resource.address])
    return {service: list(dict.fromkeys(found)) for service, found in sorted(out.items())}


def _targets(reader: GraphReader, resource: Resource | None, name: str, text: str) -> list[str]:
    """Return what an address stands for: the resource it names, or the networks it covers."""
    if resource is not None:
        named = reader.references(resource, name)
        if named and resource.type != "tailscale_device_subnet_routes":
            return [a for a in named if not a.startswith("data.")] or named
    named = [a for a in reader.in_text(text) if not a.startswith("data.")]
    if named:
        return named
    try:
        wanted = ipaddress.ip_network(text, strict=False)
    except ValueError:
        return _named_host(reader, text)
    inside = [
        r.address
        for type_, attribute in _NETWORKS.items()
        for r in reader.of_type(type_)
        for own in strings(reader.known(r, attribute))
        if _within(own, wanted)
    ]
    return inside or _named_host(reader, text)


def _within(own: str, wanted: ipaddress.IPv4Network | ipaddress.IPv6Network) -> bool:
    try:
        network = ipaddress.ip_network(own, strict=False)
    except ValueError:
        return False
    if isinstance(network, ipaddress.IPv4Network) and isinstance(wanted, ipaddress.IPv4Network):
        return network.overlaps(wanted)
    if isinstance(network, ipaddress.IPv6Network) and isinstance(wanted, ipaddress.IPv6Network):
        return network.overlaps(wanted)
    return False


def _named_host(reader: GraphReader, host: str) -> list[str]:
    bare = host.removesuffix("/32").rstrip(".").lower()
    return [
        r.address
        for r in reader.graph.resources.values()
        if r.derived_from is None and r.type not in _TWINGATE
        if any(str(reader.known(r, n) or "").rstrip(".").lower() == bare for n in _ADDRESSES)
    ]


def _label(reader: GraphReader, address: str) -> str:
    """Return the name people know a group, user or service account by."""
    resource = reader.graph.resources[address]
    for name in ("name", "email"):
        value = reader.known(resource, name)
        if isinstance(value, str) and value:
            return value
    return address


def _who(reader: GraphReader, resource: Resource, name: str, key: str, *types: str) -> list[str]:
    """Return the names behind the ids in the blocks of a resource."""
    named = [_label(reader, a) for a in reader.references(resource, name, *types)]
    listed = [t for b in blocks(reader.tree(resource, name)) for t in strings(b.get(key))]
    return [*named, *(t for t in listed if "${" not in t)]


def _shown(text: str, targets: list[str]) -> str | None:
    """Return an address as shown; one that only names a resource is told by the target."""
    if targets and text.startswith("${") and text.count("${") == 1 and text.endswith("}"):
        return None
    return text or _ANY


def _twingate(reader: GraphReader, clients: list[str]) -> Iterator[PrivateWay]:
    for resource in sorted(reader.of_type(*_TWINGATE), key=lambda r: r.address):
        if reader.known(resource, "is_active") is False:
            continue
        who = _who(reader, resource, "access_group", "group_id", "twingate_group")
        who += _who(
            reader, resource, "access_service", "service_account_id", "twingate_service_account"
        )
        for grant in reader.referrers(resource.address, "twingate_resource_access"):
            who += [
                _label(reader, a) for a in reader.references(grant, "group_id", "twingate_group")
            ]
        dynamic = "access_group" in resource.attributes or "access_service" in resource.attributes
        reaches = str(reader.tree(resource, "address") or "")
        note = None
        if not who:
            note = "who may use it is not in the code" if dynamic else "no group may use it yet"
        targets = _targets(reader, resource, "address", reaches)
        yield PrivateWay(
            service="twingate",
            address=resource.address,
            who=list(dict.fromkeys(who)),
            reaches=_shown(reaches, targets),
            ports=_protocol_ports(reader.tree(resource, "protocols")),
            targets=targets,
            runs_on=clients,
            note=note,
        )


def _protocol_ports(value: object) -> str:
    protocols = blocks(value)
    if not protocols:
        return "all"
    out: list[str] = []
    for name in ("tcp", "udp"):
        rules = blocks(protocols[0].get(name))
        policy = str(rules[0].get("policy") or "") if rules else ""
        if policy == "RESTRICTED":
            out += [f"{name} {p}" for p in strings(rules[0].get("ports"))]
        elif policy != "DENY_ALL":
            out.append(f"all {name}")
    return "all" if out == ["all tcp", "all udp"] else ", ".join(out) or "none"


def _tailscale(reader: GraphReader, clients: list[str]) -> Iterator[PrivateWay]:
    rules = [(a, r) for a in reader.of_type("tailscale_acl") for r in _rules(reader, a)]
    routes = list(reader.of_type("tailscale_device_subnet_routes"))
    for routed in routes:
        for route in strings(reader.tree(routed, "routes")) or [""]:
            who = [w for _, (names, where, _) in rules if _covers(where, route) for w in names]
            note = None if rules else "who may use it is in the tailnet's policy, not in the code"
            targets = _targets(reader, routed, "routes", route)
            yield PrivateWay(
                service="tailscale",
                address=routed.address,
                who=list(dict.fromkeys(who)),
                reaches=_shown(route, targets),
                targets=targets,
                runs_on=clients,
                note=note or (None if who else "no rule of the policy lets anybody use it"),
            )
    for acl, (who, where, ports) in rules:
        yield PrivateWay(
            service="tailscale",
            address=acl.address,
            who=[("everyone in the tailnet" if w == "*" else w) for w in who],
            reaches="everything in the tailnet" if where == "*" else where,
            ports=ports,
            targets=[] if where == "*" else _targets(reader, None, "", where),
            runs_on=clients,
        )


def _rules(reader: GraphReader, acl: Resource) -> Iterator[tuple[list[str], str, str]]:
    """Yield who, where and on which ports, for each rule of a policy file."""
    policy: Mapping[str, Any] = read_hujson(reader.tree(acl, "acl")) or {}
    hosts = policy.get("hosts")
    known = hosts if isinstance(hosts, Mapping) else {}
    for rule in blocks(policy.get("acls")):
        if rule.get("action", "accept") != "accept":
            continue
        for destination in strings(rule.get("dst")):
            where, _, ports = destination.rpartition(":")
            yield (
                strings(rule.get("src")),
                str(known.get(where, where)),
                "all" if ports == "*" else ports,
            )
    for rule in blocks(policy.get("grants")):
        ports = ", ".join(strings(rule.get("ip"))) or "all"
        for where in strings(rule.get("dst")):
            yield (
                strings(rule.get("src")),
                str(known.get(where, where)),
                "all" if ports == "*" else ports,
            )


def _covers(where: str, route: str) -> bool:
    if where == "*":
        return True
    try:
        return _within(route, ipaddress.ip_network(where, strict=False))
    except ValueError:
        return False


def _tunnels(reader: GraphReader, clients: list[str]) -> Iterator[PrivateWay]:
    guarded = {
        str(reader.known(a, "domain") or "").lower(): a
        for a in reader.of_type(
            "cloudflare_zero_trust_access_application", "cloudflare_access_application"
        )
    }
    for config in reader.of_type(
        "cloudflare_zero_trust_tunnel_cloudflared_config", "cloudflare_tunnel_config"
    ):
        for block in blocks(reader.tree(config, "config")):
            rules = blocks(block.get("ingress")) + blocks(block.get("ingress_rule"))
            for rule in rules:
                host = str(rule.get("hostname") or "")
                service = str(rule.get("service") or "")
                if not host or service.startswith("http_status"):
                    continue
                gate = guarded.get(host.lower())
                yield PrivateWay(
                    service="cloudflare",
                    address=config.address,
                    who=[_label(reader, gate.address)] if gate else ["anyone on the internet"],
                    reaches=service,
                    targets=_service_targets(reader, service),
                    runs_on=clients,
                    note=f"at {host}" + ("" if gate else ", with no access policy in the code"),
                )
    for route in reader.of_type(
        "cloudflare_zero_trust_tunnel_cloudflared_route", "cloudflare_tunnel_route"
    ):
        network = str(reader.tree(route, "network") or "")
        yield PrivateWay(
            service="cloudflare",
            address=route.address,
            who=["devices enrolled in the Cloudflare account"],
            reaches=network or _ANY,
            targets=_targets(reader, route, "network", network),
            runs_on=clients,
        )


def _service_targets(reader: GraphReader, service: str) -> list[str]:
    host = service.partition("://")[2] or service
    named = [a for a in reader.in_text(service) if not a.startswith("data.")]
    return named or _named_host(reader, host.partition("/")[0].partition(":")[0])
