"""Build the access map: reach, permissions and what is worth a look.

:func:`access_map` reads the graph alone. Given the paths the load uses, it also checks each
one against the rules, so a path the infrastructure would refuse is seen before it is built.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Final

from stackweight.access.firewalls import firewalls
from stackweight.access.fronts import fronts_of
from stackweight.access.model import AccessMap, Finding, PathCheck, Reach, RolePermission
from stackweight.access.paths import check_path, way_out
from stackweight.access.permissions import permissions
from stackweight.access.private import private_ways
from stackweight.access.reach import reach_of
from stackweight.access.reader import GraphReader
from stackweight.graph.build import StackGraph

__all__ = ["access_map"]

_ADMIN_PORTS: Final = {"22": "SSH", "3389": "remote desktop"}
_DATABASES: Final = frozenset(
    {
        *("aws_db_instance", "aws_rds_cluster", "aws_redshift_cluster", "aws_docdb_cluster"),
        *("aws_elasticache_cluster", "aws_elasticache_replication_group"),
        *("google_sql_database_instance", "azurerm_mssql_server"),
        *("azurerm_postgresql_flexible_server", "azurerm_redis_cache", "supabase_project"),
        *("neon_project", "mongodbatlas_advanced_cluster", "mongodbatlas_cluster"),
        "upstash_redis_database",
    }
)


def access_map(
    graph: StackGraph, paths: Iterable[tuple[str, str]] = ()
) -> tuple[AccessMap, list[PathCheck]]:
    """Return the access map of ``graph`` and the answer for each path.

    Args:
        graph: The stack.
        paths: ``(caller, called)`` pairs the load sends traffic along.

    Returns:
        The map, whose findings include every path the rules refuse, and one
        :class:`PathCheck` per pair, in the order given.
    """
    reader = GraphReader(graph)
    walls = firewalls(reader)
    fronts = fronts_of(reader)
    reaches: list[Reach] = []
    for resource in graph.resources.values():
        found = None if resource.derived_from else reach_of(reader, resource, walls)
        if found is not None:
            front = fronts.get(resource.address, [])
            reaches.append(found.model_copy(update={"front": front}) if front else found)
    allowed = permissions(reader)
    checks = [
        check_path(reader, source, target, walls, allowed, reaches) for source, target in paths
    ]
    findings = [
        *(f for r in reaches for f in _reach_findings(graph, r)),
        *_wildcards(allowed),
        *_no_way_out(reader),
        *(_refused(c) for c in checks if c.allowed == "no"),
    ]
    order = {"warning": 0, "info": 1}
    unique = {(f.code, f.address, f.message): f for f in findings}
    ranked = sorted(unique.values(), key=lambda f: (order[f.severity], f.code, f.address))
    found_map = AccessMap(
        reach=reaches, private=private_ways(reader), permissions=allowed, findings=ranked
    )
    return found_map, checks


def _reach_findings(graph: StackGraph, reach: Reach) -> Iterable[Finding]:
    open_to_all = [o for o in reach.origins if o.kind == "internet"]
    if reach.level != "internet" or not open_to_all:
        return
    rules = [o.via for o in open_to_all if o.via is not None and o.via != reach.address]
    if reach.front:
        edge = "Cloudflare" if any("cloudflare" in f for f in reach.front) else "CloudFront"
        yield Finding(
            code="origin_open",
            severity="warning",
            address=reach.address,
            message=(
                f"{reach.address} sits behind {edge} but lets the whole internet in, so "
                f"traffic can go around {edge}. Allow only {edge}'s addresses."
            ),
            related=[*reach.front, *rules],
        )
    for origin in open_to_all:
        name = _ADMIN_PORTS.get(origin.ports)
        if name is not None:
            yield Finding(
                code="admin_port_open",
                severity="warning",
                address=reach.address,
                message=f"{name} on {reach.address} is open to the whole internet.",
                related=rules,
            )
    if graph.resources[reach.address].type in _DATABASES:
        yield Finding(
            code="database_open",
            severity="warning",
            address=reach.address,
            message=(
                f"{reach.address} accepts connections from any address. Only its password "
                "stands between it and the internet."
            ),
            related=rules,
        )


def _wildcards(allowed: list[RolePermission]) -> Iterable[Finding]:
    for item in allowed:
        wide = [a for a in item.actions if a == "*" or a.endswith(":*")]
        by_aws = item.policy is not None and item.policy.startswith("arn:aws:iam::aws:")
        if by_aws and "*" not in wide:
            continue
        if item.effect != "allow" or not wide or item.resource != "*":
            continue
        what = "everything" if "*" in wide else ", ".join(a.partition(":")[0] for a in wide)
        yield Finding(
            code="wildcard_permission",
            severity="warning" if "*" in wide else "info",
            address=item.holder,
            message=f"{item.holder} may do {what} on every resource through {item.role}."
            if "*" in wide
            else f"{item.holder} has full {what} access to every resource through {item.role}.",
            related=[item.role, *([item.policy] if item.policy else [])],
        )


def _no_way_out(reader: GraphReader) -> Iterable[Finding]:
    for function in reader.of_type("aws_lambda_function"):
        if way_out(reader, function) == "no":
            yield Finding(
                code="no_way_out",
                severity="info",
                address=function.address,
                message=(
                    f"{function.address} runs in a subnet with no NAT gateway, so it cannot "
                    "reach services outside AWS. A function never gets a public address."
                ),
                related=reader.references(function, "vpc_config", "aws_subnet"),
            )


def _refused(check: PathCheck) -> Finding:
    return Finding(
        code="path_not_allowed",
        severity="warning",
        address=check.source,
        message=f"{check.source} uses {check.target} in the load, but {check.reason}.",
        related=[check.target],
    )
