"""Read what each firewall lets in and out: security groups, NSGs and VPC firewall rules."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any, Final

from stackweight.access.model import AccessOrigin
from stackweight.access.origins import address_origins, port_range, prefix_list_origin
from stackweight.access.reader import GraphReader, blocks, strings
from stackweight.models.resource import Resource

__all__ = ["GROUP_TYPES", "Firewall", "firewalls", "firewalls_of", "google_firewalls"]

GROUP_TYPES: Final = (
    "aws_security_group",
    "aws_default_security_group",
    "azurerm_network_security_group",
)
_AWS_RULE_TYPES: Final = {
    "aws_security_group_rule": None,
    "aws_vpc_security_group_ingress_rule": "ingress",
    "aws_vpc_security_group_egress_rule": "egress",
}
_MEMBER_NAMES: Final = ("security_groups", "group_id", "group_name")
_AZURE_ASSOCIATIONS: Final = {
    "azurerm_subnet_network_security_group_association": "subnet_id",
    "azurerm_network_interface_security_group_association": "network_interface_id",
}


@dataclass(slots=True)
class Firewall:
    """What one firewall lets through.

    Attributes:
        address: The security group or firewall rule.
        inbound: Who may connect to its members.
        outbound: Who its members may connect to.
    """

    address: str
    inbound: list[AccessOrigin] = field(default_factory=list)
    outbound: list[AccessOrigin] = field(default_factory=list)

    def add(self, origins: list[AccessOrigin], *, inbound: bool) -> None:
        """Add rules in one direction, leaving out repeats."""
        side = self.inbound if inbound else self.outbound
        side.extend(o for o in origins if o not in side)


def firewalls(reader: GraphReader) -> dict[str, Firewall]:
    """Return every security group and NSG of the stack with its rules."""
    found = {r.address: Firewall(r.address) for r in reader.of_type(*GROUP_TYPES)}
    for resource in reader.of_type("aws_security_group", "aws_default_security_group"):
        for name, inbound in (("ingress", True), ("egress", False)):
            group = found[resource.address]
            for block in blocks(reader.tree(resource, name)):
                group.add(_aws_block(reader, block, resource, name), inbound=inbound)
            _unread(reader, resource, name, group, inbound=inbound)
    for resource in reader.of_type(*_AWS_RULE_TYPES):
        _aws_rule(reader, resource, found)
    for resource in reader.of_type("azurerm_network_security_group"):
        for block in blocks(reader.tree(resource, "security_rule")):
            _azure_rule(reader, block, found[resource.address])
        _unread(reader, resource, "security_rule", found[resource.address], inbound=True)
    for resource in reader.of_type("azurerm_network_security_rule"):
        block = {n: reader.tree(resource, n) for n in resource.attributes}
        for address in reader.targets(
            resource, "network_security_group_name", "azurerm_network_security_group"
        ):
            _azure_rule(reader, block, found[address])
    return found


def _unread(
    reader: GraphReader, resource: Resource, name: str, group: Firewall, *, inbound: bool
) -> None:
    """Add an unknown origin when the rules are there but hold nothing that can be read."""
    if resource.attributes.get(name) is None or blocks(reader.tree(resource, name)):
        return
    reason = reader.unknown_reason(resource, name)
    if reason is not None:
        group.add([AccessOrigin(kind="unknown", name=reason, via=group.address)], inbound=inbound)


def _aws_block(
    reader: GraphReader, block: Mapping[str, Any], group: Resource, name: str
) -> list[AccessOrigin]:
    """Return who one rule block lets in; Ansible's ``ec2_security_group`` has its own names."""
    via = group.address
    listed = strings(block.get("ports"))
    ports = (
        ", ".join(listed)
        if listed
        else port_range(
            block.get("from_port"),
            block.get("to_port"),
            "-1" if block.get("proto") == "all" else block.get("protocol"),
        )
    )
    names = ("cidr_blocks", "ipv6_cidr_blocks", "cidr_ip", "cidr_ipv6")
    out = address_origins(reader, [t for n in names for t in strings(block.get(n))], ports, via)
    for text in [*strings(block.get("prefix_list_ids")), *strings(block.get("ip_prefix"))]:
        out.append(prefix_list_origin(reader, text, ports, via))
    members = [t for n in _MEMBER_NAMES for t in strings(block.get(n))]
    named = [a for text in members for a in _group_named(reader, text)]
    if members and not named:
        named = reader.references(group, name, "aws_security_group")
    if block.get("self") is True:
        named.append(group.address)
    out.extend(
        AccessOrigin(kind="group", name=a, ports=ports, via=via) for a in dict.fromkeys(named)
    )
    if not out:
        out.append(AccessOrigin(kind="unknown", name="the rule's source is not known", via=via))
    return out


def _group_named(reader: GraphReader, text: str) -> list[str]:
    found = reader.in_text(text)
    if found or "${" in text:
        return found
    named = reader.named(text, ("aws_security_group",))
    return [named] if named is not None else []


def _aws_rule(reader: GraphReader, rule: Resource, found: dict[str, Firewall]) -> None:
    direction = _AWS_RULE_TYPES[rule.type] or reader.known(rule, "type")
    holders = reader.targets(rule, "security_group_id", "aws_security_group")
    ports = port_range(
        reader.known(rule, "from_port"),
        reader.known(rule, "to_port"),
        reader.known(rule, "ip_protocol") or reader.known(rule, "protocol"),
    )
    cidrs = [
        text
        for name in ("cidr_blocks", "ipv6_cidr_blocks", "cidr_ipv4", "cidr_ipv6")
        for text in strings(reader.tree(rule, name))
    ]
    via = rule.address
    origins = address_origins(reader, cidrs, ports, via)
    for name in ("prefix_list_ids", "prefix_list_id"):
        origins.extend(
            prefix_list_origin(reader, text, ports, via)
            for text in strings(reader.tree(rule, name))
        )
    groups = [
        a
        for name in ("source_security_group_id", "referenced_security_group_id")
        for a in reader.targets(rule, name, "aws_security_group")
    ]
    if reader.known(rule, "self") is True:
        groups.extend(holders)
    origins.extend(AccessOrigin(kind="group", name=a, ports=ports, via=via) for a in groups)
    if not origins:
        origins = [AccessOrigin(kind="unknown", name="the rule's source is not known", via=via)]
    for holder in holders:
        if holder in found:
            found[holder].add(origins, inbound=direction != "egress")


def _azure_rule(reader: GraphReader, block: Mapping[str, Any], group: Firewall) -> None:
    if str(block.get("access")).lower() != "allow":
        return
    inbound = str(block.get("direction")).lower() != "outbound"
    side = "source" if inbound else "destination"
    ports = ", ".join(
        "all" if p == "*" else p
        for p in strings(block.get("destination_port_range"))
        + strings(block.get("destination_port_ranges"))
    )
    values = strings(block.get(f"{side}_address_prefix"))
    values += strings(block.get(f"{side}_address_prefixes"))
    origins = address_origins(reader, values, ports or "all", group.address)
    for text in strings(block.get(f"{side}_application_security_group_ids")):
        origins.extend(
            AccessOrigin(kind="group", name=a, ports=ports or "all", via=group.address)
            for a in reader.in_text(text)
        )
    if not origins:
        origins = [
            AccessOrigin(kind="unknown", name="the rule's source is not known", via=group.address)
        ]
    group.add(origins, inbound=inbound)


def firewalls_of(
    reader: GraphReader, resource: Resource, known: Mapping[str, Firewall]
) -> list[str]:
    """Return the addresses of the security groups and NSGs that guard ``resource``."""
    own = [a for a in reader.references(resource, None) if a in known]
    for template in reader.references(resource, None, "aws_launch_template"):
        own.extend(a for a in reader.references(template, None) if a in known)
    if resource.provider == "azure":
        nics = reader.references(resource, None, "azurerm_network_interface")
        places = [*nics, *(s for n in nics for s in reader.references(n, None, "azurerm_subnet"))]
        places.extend(reader.references(resource, None, "azurerm_subnet"))
        for place in places:
            for link in reader.referrers(place, *_AZURE_ASSOCIATIONS):
                own.extend(a for a in reader.references(link, None) if a in known)
    return list(dict.fromkeys(own))


def google_firewalls(reader: GraphReader, resource: Resource) -> Iterator[Firewall]:
    """Yield the VPC firewall rules that apply to a Google Cloud instance, by target tag."""
    tags = set(strings(reader.known(resource, "tags")))
    networks = set(reader.references(resource, "network_interface"))
    for rule in reader.of_type("google_compute_firewall"):
        wanted = set(strings(reader.known(rule, "target_tags")))
        rule_networks = set(reader.references(rule, "network"))
        in_network = (
            not rule_networks or not networks or bool(rule_networks & _around(reader, networks))
        )
        if (wanted and not wanted & tags) or not in_network:
            continue
        if not blocks(reader.tree(rule, "allow")) or reader.known(rule, "disabled") is True:
            continue
        ports = ", ".join(
            p for b in blocks(reader.tree(rule, "allow")) for p in strings(b.get("ports"))
        )
        inbound = str(reader.known(rule, "direction") or "INGRESS").upper() != "EGRESS"
        name = "source_ranges" if inbound else "destination_ranges"
        origins = address_origins(
            reader, strings(reader.tree(rule, name)), ports or "all", rule.address
        )
        origins.extend(
            AccessOrigin(kind="group", name=f"tag {t}", ports=ports or "all", via=rule.address)
            for t in strings(reader.known(rule, "source_tags"))
        )
        firewall = Firewall(rule.address)
        firewall.add(origins, inbound=inbound)
        yield firewall


def _around(reader: GraphReader, places: set[str]) -> set[str]:
    """Return networks with the networks of the subnetworks among them."""
    out = set(places)
    for place in places:
        out.update(reader.references(place, "network"))
    return out
