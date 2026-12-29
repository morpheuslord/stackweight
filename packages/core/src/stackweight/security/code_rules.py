"""What each firewall of the code lets in, written the way the running ones are.

The access map says who a rule lets in, in words. To tell a rule that somebody added by hand from
one that is in the code, the ranges and the ports themselves are needed: :func:`code_rules` returns
them, with every reference followed to the firewall or the network it names.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any, Final

from stackweight.access.origins import port_range
from stackweight.access.reader import GraphReader, blocks, strings
from stackweight.models.resource import Resource
from stackweight.security.assets import protocol_word
from stackweight.security.model import LiveRule

__all__ = ["CodeRules", "code_rules", "covers", "rule_text", "rules_in", "same_address"]

_AWS_RULES: Final = ("aws_security_group_rule", "aws_vpc_security_group_ingress_rule")
_RANGES: Final = (
    *("cidr_blocks", "ipv6_cidr_blocks", "cidr_ip", "cidr_ipv6", "cidr_ipv4"),
    *("prefix_list_ids", "prefix_list_id"),
)
_GROUPS: Final = (
    *("security_groups", "group_id", "source_security_group_id", "referenced_security_group_id"),
)
_FIREWALLS: Final = (
    *("aws_security_group", "azurerm_network_security_group", "google_compute_firewall"),
)
_MAX_PORT: Final = 65_535


@dataclass(slots=True)
class CodeRules:
    """The rules of one firewall.

    Attributes:
        rules: What it lets in. The source of a rule for another firewall is its address in the
            code.
        whole: Whether every rule could be read. When one could not, a running rule that is not
            in ``rules`` may still be in the code.
    """

    rules: list[LiveRule] = field(default_factory=list)
    whole: bool = True


def same_address(source: str) -> str:
    """Return an address range as it is written everywhere: ``10.0.0.0/16`` for ``10.0.1.0/16``."""
    if source.lower() in ("*", "internet", "any"):
        return "0.0.0.0/0"
    try:
        return str(ipaddress.ip_network(source, strict=False))
    except ValueError:
        return source


def _span(ports: str) -> tuple[int, int] | None:
    low, _, high = ports.partition("-")
    if ports == "all":
        return 0, _MAX_PORT
    return (int(low), int(high or low)) if low.isdigit() and (high or low).isdigit() else None


def covers(wide: LiveRule, narrow: LiveRule) -> bool:
    """Whether everything that ``narrow`` lets in is let in by ``wide`` as well."""
    if wide.protocol not in ("all", narrow.protocol):
        return False
    outer, inner = _span(wide.ports), _span(narrow.ports)
    if wide.ports != narrow.ports and (
        outer is None or inner is None or outer[0] > inner[0] or outer[1] < inner[1]
    ):
        return False
    if wide.source == narrow.source:
        return True
    try:
        big = ipaddress.ip_network(wide.source)
        small = ipaddress.ip_network(narrow.source)
    except ValueError:
        return False
    return big.version == small.version and small.subnet_of(big)  # type: ignore[arg-type]


def code_rules(reader: GraphReader) -> dict[str, CodeRules]:
    """Return what each firewall of the code lets in, by its address."""
    found = {r.address: CodeRules() for r in reader.of_type(*_FIREWALLS) if r.mode == "managed"}
    for group in reader.of_type("aws_security_group"):
        if group.address in found:
            _inline(reader, group, "ingress", found[group.address])
    for rule in reader.of_type(*_AWS_RULES):
        if rule.type == "aws_security_group_rule" and reader.known(rule, "type") == "egress":
            continue
        block = {name: reader.tree(rule, name) for name in rule.attributes}
        block["protocol"] = block.get("ip_protocol") or block.get("protocol")
        _put(found, reader.targets(rule, "security_group_id", "aws_security_group"), reader, block)
    for group in reader.of_type("azurerm_network_security_group"):
        if group.address in found:
            _inline(reader, group, "security_rule", found[group.address], azure=True)
    for rule in reader.of_type("azurerm_network_security_rule"):
        block = {name: reader.tree(rule, name) for name in rule.attributes}
        wanted = "azurerm_network_security_group"
        for address in reader.targets(rule, "network_security_group_name", wanted):
            if address in found:
                _azure(reader, block, found[address])
    for rule in reader.of_type("google_compute_firewall"):
        if rule.address in found:
            _google(reader, rule, found[rule.address])
    for rules in found.values():
        rules.rules = list(dict.fromkeys(rules.rules))
    return found


def _put(
    found: Mapping[str, CodeRules],
    holders: Iterable[str],
    reader: GraphReader,
    block: Mapping[str, Any],
) -> None:
    for holder in holders:
        if holder in found:
            _aws(reader, block, holder, found[holder])


def _inline(
    reader: GraphReader, group: Resource, name: str, out: CodeRules, *, azure: bool = False
) -> None:
    listed = blocks(reader.tree(group, name))
    if not listed and reader.unknown_reason(group, name):
        out.whole = False
    for block in listed:
        if azure:
            _azure(reader, block, out)
        else:
            _aws(reader, block, group.address, out)


def _aws(reader: GraphReader, block: Mapping[str, Any], own: str, out: CodeRules) -> None:
    protocol = protocol_word(block.get("protocol") or block.get("proto"))
    low, high = block.get("from_port"), block.get("to_port")
    listed = strings(block.get("ports"))
    if low is None and protocol in ("tcp", "udp") and not listed:
        out.whole = False
        return
    ports = listed or [port_range(low, high, "-1" if protocol in ("all", "icmp") else protocol)]
    sources = [t for n in _RANGES for t in strings(block.get(n))]
    members = [t for n in _GROUPS for t in strings(block.get(n))]
    if block.get("self") is True:
        members.append(f"${{{own}.id}}")
    if not sources and not members:
        out.whole = False
    _add(reader, [*sources, *members], ports, protocol, out)


def _azure(reader: GraphReader, block: Mapping[str, Any], out: CodeRules) -> None:
    if (
        str(block.get("access")).lower() != "allow"
        or str(block.get("direction")).lower() != "inbound"
    ):
        return
    ports = strings(block.get("destination_port_range"))
    ports += strings(block.get("destination_port_ranges"))
    sources = [
        t
        for n in ("source_address_prefix", "source_address_prefixes")
        for t in strings(block.get(n))
    ]
    sources += strings(block.get("source_application_security_group_ids"))
    if not sources or not ports:
        out.whole = False
    _add(reader, sources, ports, protocol_word(block.get("protocol")), out)


def _google(reader: GraphReader, rule: Resource, out: CodeRules) -> None:
    if str(reader.known(rule, "direction") or "INGRESS").upper() == "EGRESS":
        return
    if reader.known(rule, "disabled") is True:
        return
    sources = strings(reader.tree(rule, "source_ranges"))
    sources += [f"tag {t}" for t in strings(reader.tree(rule, "source_tags"))]
    sources += strings(reader.tree(rule, "source_service_accounts"))
    allowed = blocks(reader.tree(rule, "allow"))
    if any(reader.unknown_reason(rule, n) for n in ("source_ranges", "source_tags", "allow")):
        out.whole = False
    for block in allowed:
        ports = strings(block.get("ports")) or ["all"]
        _add(reader, sources or ["0.0.0.0/0"], ports, protocol_word(block.get("protocol")), out)


def _add(
    reader: GraphReader,
    sources: Iterable[str],
    ports: Iterable[str],
    protocol: str,
    out: CodeRules,
) -> None:
    for source in sources:
        found = _source(reader, source)
        if found is None:
            out.whole = False
            continue
        for port in ports:
            if "${" in port:
                out.whole = False
                continue
            wide = port in ("*", "0-65535", "1-65535", "0-0", "-1")
            shown = "all" if wide or protocol in ("all", "icmp") else port
            out.rules.append(
                LiveRule.model_validate(
                    {"source": found[0], "kind": found[1], "ports": shown, "protocol": protocol}
                )
            )


def _source(reader: GraphReader, text: str) -> tuple[str, str] | None:
    """Return who a rule names, or ``None`` when the code does not settle it."""
    if "${" not in text:
        address = same_address(text)
        if ("/" in address and address != text) or _is_address(address):
            return address, "address"
        named = reader.named(text, ("aws_security_group",))
        return (named, "group") if named else (text, "service")
    for address in reader.in_text(text):
        resource = reader.graph.resources[address]
        if resource.type.endswith(("security_group",)):
            return address, "group"
        if text.endswith(".cidr_block}"):
            known = reader.known(resource, "cidr_block")
            return (same_address(known), "address") if isinstance(known, str) else None
    return None


def _is_address(text: str) -> bool:
    try:
        ipaddress.ip_network(text, strict=False)
    except ValueError:
        return False
    return True


def rule_text(rule: LiveRule) -> str:
    """Return who a rule lets in and where, in words: ``anyone on port 22``."""
    who = "anyone" if rule.source in ("0.0.0.0/0", "::/0") else rule.source
    if rule.ports == "all":
        where = "every port" if rule.protocol in ("all", "tcp") else f"{rule.protocol}"
    else:
        many = "ports" if any(c in rule.ports for c in "-,") else "port"
        where = f"{many} {rule.ports}" + ("" if rule.protocol != "udp" else " (UDP)")
    return f"{who} on {where}"


def rules_in(rules: Iterable[LiveRule]) -> Iterator[LiveRule]:
    """Yield running rules with their address ranges written like those of the code."""
    for rule in rules:
        source = same_address(rule.source) if rule.kind != "group" else rule.source
        address = _is_address(source)
        yield rule.model_copy(
            update={"source": source, "kind": "address" if address else rule.kind}
        )
