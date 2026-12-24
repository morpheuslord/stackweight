"""Check whether the stack's rules let one resource use another."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Final, Literal

from stackweight.access.firewalls import Firewall, firewalls_of
from stackweight.access.model import AccessOrigin, PathCheck, Reach, RolePermission
from stackweight.access.permissions import COMPUTE_TYPES
from stackweight.access.policies import SERVICE_TYPES
from stackweight.access.reader import GraphReader, blocks
from stackweight.models.resource import Resource

__all__ = ["check_path", "way_out"]

type Answer = Literal["yes", "no", "unknown"]

_API_SERVICES: Final = frozenset(
    t
    for service, types in SERVICE_TYPES.items()
    if service not in {"rds-db", "elasticache", "logs", "es", "redshift-data"}
    for t in types
)
"""AWS services called over their own API, where a policy decides and no security group does."""


def check_path(
    reader: GraphReader,
    source: str,
    target: str,
    walls: Mapping[str, Firewall],
    allowed: Sequence[RolePermission],
    reaches: Sequence[Reach],
) -> PathCheck:
    """Return whether ``source`` may connect to and use ``target``, and why not."""
    caller = reader.graph.resources.get(_root(reader, source))
    called = reader.graph.resources.get(_root(reader, target))
    if caller is None or (called is None and target in reader.graph.resources):
        return PathCheck(source=source, target=target)
    network, why_network = _network(reader, caller, called, walls, reaches)
    permission, why_permission = _permission(caller, called, allowed)
    reasons = [
        why
        for answer, why in ((network, why_network), (permission, why_permission))
        if answer in ("no", "unknown") and why
    ]
    return PathCheck(
        source=source,
        target=target,
        network=network,
        permission=permission,
        reason="; ".join(reasons) or None,
    )


def _root(reader: GraphReader, address: str) -> str:
    """Return the resource the code declares for a derived one."""
    resource = reader.graph.resources.get(address)
    while resource is not None and resource.derived_from is not None:
        address = resource.derived_from
        resource = reader.graph.resources.get(address)
    return address


def _permission(
    caller: Resource, called: Resource | None, allowed: Sequence[RolePermission]
) -> tuple[Answer | None, str | None]:
    if called is None or called.type not in _API_SERVICES or caller.type not in COMPUTE_TYPES:
        return None, None
    if caller.provider != "aws" or called.mode != "managed":
        return None, None
    held = [p for p in allowed if p.holder == caller.address]
    if any(p.effect == "deny" and p.known and called.address in p.targets for p in held):
        return "unknown", f"a policy denies part of what {called.address} offers"
    if any(p.effect == "allow" and p.known and called.address in p.targets for p in held):
        return "yes", None
    if any(not p.known for p in held):
        return "unknown", f"a policy of {caller.address} could not be read"
    if not held:
        return "no", f"it has no role that allows anything on {called.address}"
    return "no", f"no policy of its role covers {called.address}"


def _network(
    reader: GraphReader,
    caller: Resource,
    called: Resource | None,
    walls: Mapping[str, Firewall],
    reaches: Sequence[Reach],
) -> tuple[Answer | None, str | None]:
    if called is not None and called.type in _API_SERVICES:
        return None, None
    mine = [walls[g] for g in firewalls_of(reader, caller, walls)]
    outside = called is None or called.provider != caller.provider
    if outside and caller.provider == "aws":
        return _out(reader, caller, mine)
    if called is None:
        return None, None
    theirs = [walls[g] for g in firewalls_of(reader, called, walls)]
    if not theirs:
        return None, None
    reach = next((r for r in reaches if r.address == called.address), None)
    inbound = [o for wall in theirs for o in wall.inbound]
    answer = _lets_in(inbound, {w.address for w in mine}, caller, reach)
    if answer == "no":
        return "no", f"no rule of {_names(theirs)} lets it in"
    if mine and not any(w.outbound for w in mine) and _from_terraform(reader, mine):
        return "no", f"{_names(mine)} allows nothing out"
    return answer, None if answer == "yes" else f"a rule of {_names(theirs)} is not known"


def _lets_in(
    inbound: Sequence[AccessOrigin], groups: set[str], caller: Resource, reach: Reach | None
) -> Answer:
    public = reach is not None and reach.public_address is True
    for origin in inbound:
        if origin.kind == "internet" and (groups or public):
            return "yes"
        if origin.kind == "group" and origin.name in groups:
            return "yes"
        if origin.kind == "network" and groups:
            return "yes"
        if public and origin.kind == "cloudflare" and caller.provider == "cloudflare":
            return "yes"
        if public and origin.kind == "cloudfront" and caller.type == "aws_cloudfront_distribution":
            return "yes"
    if any(o.kind in ("unknown", "addresses") for o in inbound):
        return "unknown"
    return "no"


def _out(
    reader: GraphReader, caller: Resource, mine: Sequence[Firewall]
) -> tuple[Answer | None, str | None]:
    """Whether an AWS resource can open a connection to the internet."""
    if caller.type not in COMPUTE_TYPES:
        return None, None
    if mine and not any(w.outbound for w in mine) and _from_terraform(reader, mine):
        return "no", f"{_names(mine)} allows nothing out"
    answer = way_out(reader, caller)
    if answer == "no":
        return "no", "its subnet has no route to the internet"
    return answer, None if answer == "yes" else "its route to the internet is not known"


def way_out(reader: GraphReader, caller: Resource) -> Answer:
    """Return whether a function or instance can reach the internet from where it runs."""
    function = caller.type == "aws_lambda_function"
    if function and not blocks(reader.tree(caller, "vpc_config")):
        return "yes"
    subnets = reader.references(caller, None, "aws_subnet")
    if not subnets:
        return "unknown"
    answers = {_subnet_out(reader, reader.graph.resources[s], nat_only=function) for s in subnets}
    return "no" if "no" in answers else "unknown" if "unknown" in answers else "yes"


def _subnet_out(reader: GraphReader, subnet: Resource, *, nat_only: bool) -> Answer:
    if subnet.mode != "managed":
        return "unknown"
    tables = [
        t
        for link in reader.referrers(subnet.address, "aws_route_table_association")
        for t in reader.references(link, "route_table_id")
    ]
    if not tables:
        shared = list(reader.of_type("aws_default_route_table", "aws_main_route_table_association"))
        return "unknown" if shared else "no"
    for address in tables:
        table = reader.graph.resources[address]
        if table.mode != "managed":
            return "unknown"
        holders = [table, *reader.referrers(address, "aws_route")]
        gateways = {t for h in holders for t in reader.references(h, None)}
        kinds = {reader.graph.resources[g].type for g in gateways}
        if "aws_nat_gateway" in kinds or "aws_instance" in kinds:
            return "yes"
        if "aws_internet_gateway" in kinds:
            return "no" if nat_only else "yes"
        if kinds & {"aws_ec2_transit_gateway", "aws_vpn_gateway"}:
            return "unknown"
    return "no"


def _from_terraform(reader: GraphReader, groups: Sequence[Firewall]) -> bool:
    """Terraform removes AWS's own allow-all egress rule from the groups it creates."""
    refs = [reader.graph.resources[g.address] for g in groups]
    return all(
        r.type == "aws_security_group"
        and r.mode == "managed"
        and r.source_ref is not None
        and r.source_ref.file.endswith((".tf", ".tf.json"))
        for r in refs
    )


def _names(groups: Sequence[Firewall]) -> str:
    return " or ".join(g.address for g in groups)
