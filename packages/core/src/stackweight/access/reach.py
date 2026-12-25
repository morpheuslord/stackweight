"""Work out how far each resource can be reached from.

A security group open to the internet does not expose an instance that has no public address,
and a load balancer that only takes Cloudflare's addresses is reached by Cloudflare alone.
:func:`reach_of` puts the rules and the public address together.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from typing import Final

from stackweight.access.firewalls import Firewall, firewalls_of, google_firewalls
from stackweight.access.model import AccessOrigin, Reach, ReachLevel
from stackweight.access.origins import address_origins
from stackweight.access.reader import GraphReader, blocks, strings
from stackweight.models.resource import Resource

__all__ = ["COVERED_TYPES", "reach_of"]

_CLOUDFRONT_SERVICE: Final = "cloudfront.amazonaws.com"
_CLOUDFRONT_USER: Final = re.compile(
    r"arn:aws[a-z-]*:iam::cloudfront:user/CloudFront Origin Access Identity [A-Z0-9]+$"
)
"""The name of an origin access identity, CloudFront's older way into a bucket."""

_ORDER: Final[tuple[ReachLevel, ...]] = (
    *("internet", "unknown", "addresses", "cloudflare", "cloudfront", "network", "closed"),
)
_LEVELS: Final[Mapping[str, ReachLevel]] = {
    "internet": "internet",
    "unknown": "unknown",
    "addresses": "addresses",
    "service": "addresses",
    "cloudflare": "cloudflare",
    "cloudfront": "cloudfront",
    "network": "network",
    "group": "network",
}
_AWS_GUARDED: Final = frozenset(
    {
        *("aws_instance", "aws_lb", "aws_db_instance", "aws_rds_cluster", "aws_ecs_service"),
        *("aws_elasticache_cluster", "aws_elasticache_replication_group", "aws_autoscaling_group"),
        *("aws_redshift_cluster", "aws_opensearch_domain", "aws_docdb_cluster", "aws_msk_cluster"),
        *("aws_neptune_cluster", "aws_memorydb_cluster", "aws_mq_broker"),
    }
)
_AZURE_GUARDED: Final = frozenset(
    {"azurerm_linux_virtual_machine", "azurerm_windows_virtual_machine"}
)
_ALWAYS_PUBLIC: Final = frozenset(
    {
        *("aws_cloudfront_distribution", "aws_api_gateway_rest_api", "aws_apigatewayv2_api"),
        *("aws_lambda_function_url", "aws_globalaccelerator_accelerator"),
        *("azurerm_cdn_frontdoor_profile", "google_compute_global_forwarding_rule"),
        *("cloudflare_workers_route", "cloudflare_workers_custom_domain"),
        *("cloudflare_pages_project", "cloudflare_r2_custom_domain", "vercel_project"),
        *("netlify_site", "supabase_edge_function"),
    }
)
_MANAGED_DATABASES: Final = frozenset(
    {
        *("supabase_project", "neon_project", "upstash_redis_database"),
        *("mongodbatlas_advanced_cluster", "mongodbatlas_cluster", "rediscloud_subscription"),
    }
)
_AZURE_PUBLIC_FLAG: Final = "public_network_access_enabled"
COVERED_TYPES: Final = (
    _AWS_GUARDED
    | _AZURE_GUARDED
    | _ALWAYS_PUBLIC
    | _MANAGED_DATABASES
    | {"google_compute_instance", "google_cloud_run_v2_service", "google_sql_database_instance"}
    | {"aws_s3_bucket", "azurerm_mssql_server", "azurerm_postgresql_flexible_server"}
    | {"azurerm_storage_account", "azurerm_redis_cache", "azurerm_linux_web_app"}
)
"""Types the map gives a reach for; the others have no address of their own."""


def reach_of(
    reader: GraphReader, resource: Resource, firewalls: Mapping[str, Firewall]
) -> Reach | None:
    """Return how far ``resource`` can be reached from, or ``None`` for a type not covered."""
    if resource.type not in COVERED_TYPES or resource.mode != "managed":
        return None
    if resource.type in _ALWAYS_PUBLIC:
        origins = [AccessOrigin(kind="internet", via=resource.address)]
        return Reach(
            address=resource.address, level="internet", public_address=True, origins=origins
        )
    if resource.type == "aws_s3_bucket":
        return _bucket(reader, resource)
    public: bool | None
    if resource.type in _MANAGED_DATABASES:
        origins, public = _database_rules(reader, resource), True
    elif resource.type == "google_compute_instance":
        rules = [o for f in google_firewalls(reader, resource) for o in f.inbound]
        interfaces = blocks(reader.tree(resource, "network_interface"))
        origins, public = rules, any("access_config" in i for i in interfaces)
    elif resource.type.startswith("azurerm_") and resource.type not in _AZURE_GUARDED:
        origins, public = _azure_service(reader, resource)
    elif resource.type.startswith("google_"):
        origins, public = _google_service(reader, resource)
    else:
        groups = firewalls_of(reader, resource, firewalls)
        origins = [o for g in groups for o in firewalls[g].inbound]
        public = _public_address(reader, resource)
        if not groups and public:
            reason = "no security group is set, so the network's default one applies"
            origins = [AccessOrigin(kind="unknown", name=reason, via=resource.address)]
    return Reach(
        address=resource.address,
        level=_level(origins, public=public),
        public_address=public,
        origins=list(dict.fromkeys(origins)),
    )


def _level(origins: list[AccessOrigin], *, public: bool | None) -> ReachLevel:
    levels = {_LEVELS[o.kind] for o in origins}
    if not levels:
        return "closed"
    widest = next(level for level in _ORDER if level in levels)
    if public is False:
        return "unknown" if levels == {"unknown"} else "network"
    if public is None and widest not in ("network", "closed"):
        return "unknown"
    return widest


def _public_address(reader: GraphReader, resource: Resource) -> bool | None:
    if resource.type == "aws_lb":
        return reader.known(resource, "internal") is not True
    if resource.type in ("aws_db_instance", "aws_redshift_cluster"):
        reason = reader.unknown_reason(resource, "publicly_accessible")
        return None if reason else reader.known(resource, "publicly_accessible") is True
    if resource.type == "aws_instance":
        return _instance_address(reader, resource)
    if resource.type == "aws_ecs_service":
        configuration = blocks(reader.tree(resource, "network_configuration"))
        return any(b.get("assign_public_ip") is True for b in configuration)
    if resource.type in _AZURE_GUARDED:
        nics = reader.references(resource, "network_interface_ids", "azurerm_network_interface")
        return any(reader.references(n, None, "azurerm_public_ip") for n in nics)
    return None if resource.type == "aws_autoscaling_group" else False


def _instance_address(reader: GraphReader, resource: Resource) -> bool | None:
    if resource.attributes.get("associate_public_ip_address") is not None:
        if reader.unknown_reason(resource, "associate_public_ip_address"):
            return None
        return reader.known(resource, "associate_public_ip_address") is True
    if reader.referrers(resource.address, "aws_eip", "aws_eip_association"):
        return True
    subnets = reader.references(resource, "subnet_id", "aws_subnet")
    if not subnets:
        return None
    subnet = reader.graph.resources[subnets[0]]
    if subnet.mode == "data":
        return None
    return reader.known(subnet, "map_public_ip_on_launch") is True


def _bucket(reader: GraphReader, bucket: Resource) -> Reach:
    """A bucket is private unless a policy or ACL opens it and nothing blocks that."""
    blocked = any(
        reader.known(b, "block_public_policy") is True
        and reader.known(b, "restrict_public_buckets") is True
        for b in reader.referrers(bucket.address, "aws_s3_bucket_public_access_block")
    )
    origins: list[AccessOrigin] = []
    for policy in reader.referrers(bucket.address, "aws_s3_bucket_policy"):
        allowed = list(_allowed(reader, policy))
        if any(kind == "AWS" and who == "*" and not limited for kind, who, limited in allowed):
            origins.append(AccessOrigin(kind="internet", via=policy.address))
        if any(_is_cloudfront(reader, kind, who) for kind, who, _ in allowed):
            name = "CloudFront's origin access"
            origins.append(AccessOrigin(kind="cloudfront", name=name, via=policy.address))
    if blocked:
        origins = [o for o in origins if o.kind != "internet"]
    return Reach(
        address=bucket.address,
        level=_level(origins, public=True),
        public_address=True,
        origins=list(dict.fromkeys(origins)),
    )


def _allowed(reader: GraphReader, policy: Resource) -> Iterator[tuple[str, str, bool]]:
    """Yield who a policy lets in: the kind of principal, its name, and whether on conditions.

    The policy is a JSON document in the resource or an ``aws_iam_policy_document``.
    """
    document = reader.document(policy, "policy")
    for s in blocks(document.get("Statement")) if document is not None else []:
        if s.get("Effect", "Allow") != "Allow":
            continue
        principal = s.get("Principal")
        named = principal if isinstance(principal, Mapping) else {"AWS": principal}
        for kind, names in named.items():
            for name in strings(names):
                yield str(kind), name, bool(s.get("Condition"))
    if document is not None:
        return
    for data in reader.references(policy, "policy", "aws_iam_policy_document"):
        for s in blocks(reader.tree(reader.graph.resources[data], "statement")):
            if (s.get("effect") or "Allow") != "Allow":
                continue
            for p in blocks(s.get("principals")):
                kind = "AWS" if p.get("type") == "*" else str(p.get("type"))
                for name in strings(p.get("identifiers")):
                    yield kind, name, bool(s.get("condition"))


def _is_cloudfront(reader: GraphReader, kind: str, name: str) -> bool:
    """Whether a principal is CloudFront: its service, or one of its access identities."""
    if kind == "Service":
        return name == _CLOUDFRONT_SERVICE
    if _CLOUDFRONT_USER.match(name):
        return True
    return any(
        reader.graph.resources[a].type == "aws_cloudfront_origin_access_identity"
        for a in reader.in_text(name)
    )


def _database_rules(reader: GraphReader, resource: Resource) -> list[AccessOrigin]:
    """Hosted databases listen on a public address; the platform's allow list narrows it."""
    via, lists = resource.address, list[str]()
    if resource.type == "supabase_project":
        for settings in reader.referrers(resource.address, "supabase_settings"):
            document = reader.document(settings, "network")
            rules = document.get("restrictions") if document else None
            lists += strings(rules)
            via = settings.address
    elif resource.type == "neon_project":
        lists = strings(reader.tree(resource, "allowed_ips"))
    elif resource.type.startswith("mongodbatlas_"):
        entries = list(reader.of_type("mongodbatlas_project_ip_access_list"))
        lists = [
            t
            for e in entries
            for n in ("cidr_block", "ip_address")
            for t in strings(reader.tree(e, n))
        ]
        if not entries:
            reason = "the project's access list is not in the code; nothing connects without one"
            return [AccessOrigin(kind="unknown", name=reason, via=via)]
        via = entries[0].address
    if not lists:
        return [AccessOrigin(kind="internet", via=via)]
    return address_origins(reader, lists, "all", via)


def _azure_service(reader: GraphReader, resource: Resource) -> tuple[list[AccessOrigin], bool]:
    if reader.known(resource, _AZURE_PUBLIC_FLAG) is False:
        return [AccessOrigin(kind="network", name="private endpoints", via=resource.address)], False
    if "delegated_subnet_id" in resource.attributes:
        # A database server that is put into a subnet has no public endpoint:
        # https://learn.microsoft.com/en-us/azure/postgresql/flexible-server/concepts-networking-private
        return [AccessOrigin(kind="network", name="its network", via=resource.address)], False
    rules = blocks(reader.tree(resource, "network_rules"))
    if rules and str(rules[0].get("default_action")).lower() == "deny":
        return address_origins(
            reader, strings(rules[0].get("ip_rules")), "all", resource.address
        ), True
    sites = blocks(reader.tree(resource, "site_config"))
    limits = [r for s in sites for r in blocks(s.get("ip_restriction"))]
    if limits:
        texts = [
            t for r in limits for n in ("ip_address", "service_tag") for t in strings(r.get(n))
        ]
        return address_origins(reader, texts, "443", resource.address), True
    return [AccessOrigin(kind="internet", via=resource.address)], True


def _google_service(reader: GraphReader, resource: Resource) -> tuple[list[AccessOrigin], bool]:
    if resource.type == "google_cloud_run_v2_service":
        ingress = str(reader.known(resource, "ingress") or "INGRESS_TRAFFIC_ALL")
        if ingress != "INGRESS_TRAFFIC_ALL":
            return [
                AccessOrigin(kind="network", name="internal traffic", via=resource.address)
            ], False
        return [AccessOrigin(kind="internet", ports="443", via=resource.address)], True
    settings = blocks(reader.tree(resource, "settings"))
    ip = [i for s in settings for i in blocks(s.get("ip_configuration"))]
    public = not ip or ip[0].get("ipv4_enabled") is not False
    networks = [
        t for i in ip for n in blocks(i.get("authorized_networks")) for t in strings(n.get("value"))
    ]
    if not public:
        return [
            AccessOrigin(kind="network", name="its private address", via=resource.address)
        ], False
    return address_origins(reader, networks, "all", resource.address), True
