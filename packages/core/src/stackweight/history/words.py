"""Plain words for resources, edits and the money they move."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Mapping
from decimal import Decimal
from typing import Final

from stackweight.history.matching import local_address
from stackweight.load.upsize import class_family, class_rank
from stackweight.models.parsed_stack import Framework
from stackweight.models.resource import Resource
from stackweight.models.values import AttrValue, JSONValue

__all__ = [
    "FRAMEWORK_NAMES",
    "component_words",
    "count_word",
    "follow_title",
    "join",
    "labels_of",
    "money",
    "noun_of",
    "number",
    "price_title",
    "setting_words",
    "shown",
    "size_of",
    "value_text",
]

_NOUNS: Final[Mapping[str, str]] = {
    "aws_instance": "server",
    "aws_autoscaling_group": "autoscaling group",
    "aws_launch_template": "launch template",
    "aws_db_instance": "database",
    "aws_rds_cluster": "database cluster",
    "aws_rds_cluster_instance": "database node",
    "aws_dynamodb_table": "table",
    "aws_elasticache_cluster": "cache",
    "aws_elasticache_replication_group": "cache",
    "aws_opensearch_domain": "search",
    "aws_lb": "load balancer",
    "aws_alb": "load balancer",
    "aws_elb": "load balancer",
    "aws_lb_listener": "listener",
    "aws_lb_target_group": "target group",
    "aws_nat_gateway": "NAT gateway",
    "aws_eip": "public IP",
    "aws_s3_bucket": "bucket",
    "aws_sqs_queue": "queue",
    "aws_sns_topic": "topic",
    "aws_lambda_function": "function",
    "aws_cloudwatch_log_group": "logs",
    "aws_cloudfront_distribution": "CDN",
    "aws_wafv2_web_acl": "firewall",
    "aws_eks_cluster": "Kubernetes cluster",
    "aws_eks_node_group": "node group",
    "aws_ecs_service": "service",
    "aws_ecs_task_definition": "task",
    "aws_ecr_repository": "image registry",
    "aws_kms_key": "key",
    "aws_secretsmanager_secret": "secret",  # nosec B105  # what people call it, not a password
    "aws_vpc": "network",
    "aws_subnet": "subnet",
    "aws_security_group": "security group",
    "aws_ebs_volume": "disk",
    "aws_efs_file_system": "file system",
    "aws_kinesis_stream": "stream",
    "azurerm_linux_virtual_machine": "server",
    "azurerm_windows_virtual_machine": "server",
    "azurerm_storage_account": "storage account",
    "azurerm_linux_function_app": "function",
    "azurerm_windows_function_app": "function",
    "azurerm_cosmosdb_account": "database",
    "azurerm_kubernetes_cluster": "Kubernetes cluster",
    "azurerm_servicebus_queue": "queue",
    "azurerm_nat_gateway": "NAT gateway",
    "google_compute_instance": "server",
    "google_sql_database_instance": "database",
    "google_storage_bucket": "bucket",
    "google_container_cluster": "Kubernetes cluster",
    "google_container_node_pool": "node pool",
    "google_pubsub_topic": "topic",
    "google_pubsub_subscription": "subscription",
    "google_cloud_run_v2_service": "service",
    "kubernetes_deployment": "deployment",
    "kubernetes_service": "service",
    "outside_service": "service",
}
FRAMEWORK_NAMES: Final[Mapping[Framework, str]] = {
    "terraform": "Terraform",
    "ansible": "Ansible",
    "cloudformation": "CloudFormation",
    "cdk": "CDK",
    "arm": "Azure ARM",
    "bicep": "Bicep",
    "kubernetes": "Kubernetes",
}
_PREFIXES: Final = (
    *("aws_", "azurerm_", "azapi_", "google_", "kubernetes_", "cloudflare_", "vercel_"),
    *("supabase_", "netlify_", "mongodbatlas_", "neon_", "upstash_", "helm_"),
)
GENERIC: Final = frozenset(
    {"main", "this", "default", "primary", "self", "item", "resource", "a", "b", "c", "one", "all"}
)
"""Names that say nothing about what a resource is."""

_INDEX: Final = re.compile(r"\[(?:\"([^\"]*)\"|([^\]]*))\]$")
_CLOUD_NAMES: Final = ("name", "identifier", "bucket", "function_name", "cluster_id", "domain_name")
_SIZES: Final = (
    *("instance_class", "instance_type", "node_type", "vm_size", "size", "machine_type"),
    *("sku_name", "sku", "tier", "memory_size", "storage_type"),
)


def money(value: Decimal | None, *, signed: bool = False) -> str:
    """Return dollars as people read them: whole above ten, cents below."""
    if value is None:
        return "not priced"
    size = abs(value)
    text = f"{size:,.0f}" if size >= 10 or size == 0 else f"{size:,.2f}"
    if size and size < Decimal("0.005"):
        text = "0.00"
    sign = "-" if value < 0 else "+" if signed and value > 0 else ""
    return f"{sign}${text}"


def number(value: Decimal | float) -> str:
    """Return a quantity with three figures that matter and separators."""
    size = abs(float(value))
    if size >= 100 or size == int(size):
        return f"{float(value):,.0f}"
    return f"{float(value):.3g}"


def join(parts: Iterable[str]) -> str:
    """Join names as a sentence does: ``a, b and c``."""
    listed = list(parts)
    if len(listed) < 2:
        return "".join(listed)
    return f"{', '.join(listed[:-1])} and {listed[-1]}"


def count_word(count: int, noun: str) -> str:
    """Return ``1 edit`` or ``3 edits``."""
    return f"{count} {noun}" if count == 1 else f"{count} {noun}s"


def noun_of(type_name: str) -> str:
    """Return what a resource type is, in one or two words."""
    found = _NOUNS.get(type_name)
    if found is not None:
        return found
    for prefix in _PREFIXES:
        if type_name.startswith(prefix):
            return type_name.removeprefix(prefix).replace("_", " ")
    return type_name.rpartition("::")[2].replace("_", " ")


def _cloud_name(resource: Resource) -> str | None:
    tags = resource.attributes.get("tags")
    if tags is not None and isinstance(tags.value, dict):
        name = tags.value.get("Name")
        if isinstance(name, str) and name and "${" not in name:
            return name
    for key in _CLOUD_NAMES:
        value = resource.attributes.get(key)
        if value is not None and not value.is_unknown and isinstance(value.value, str):
            text = value.value.strip("/")
            if text and len(text) <= 40:
                return text
    return None


def _first_label(resource: Resource) -> str:
    noun = noun_of(resource.type)
    index = _INDEX.search(resource.address)
    name = resource.name.replace("_", "-").strip("-") or noun
    if name.lower() in GENERIC:
        cloud = _cloud_name(resource) if index is None else None
        name = cloud or f"{name} {noun}"
    if resource.derived_from is not None:
        return f"{name} {resource.address.partition('#')[2].partition('[')[0].replace('_', ' ')}"
    if resource.type == "aws_cloudwatch_log_group" and "log" not in name.lower():
        name = f"{name} logs"
    if index is None:
        return name
    key = index[1] if index[1] is not None else index[2]
    return f"{name}-{int(key) + 1}" if key.isdigit() else name if key == "*" else f"{name} {key}"


_SMALL_PARTS: Final = re.compile(
    r"attachment|association|rule|policy|listener|target_group|template|permission|mapping"
    r"|role|profile|version|configuration|notification|acl|alias|record|subnet|security_group"
)


def _is_part(resource: Resource) -> bool:
    """Whether a resource only belongs to another one, so the other keeps the plain name."""
    return _SMALL_PARTS.search(resource.type) is not None or resource.mode == "data"


def _home(resource: Resource) -> str:
    """Return the deployment, or the folder that stood for it before deployments had names."""
    return resource.deployment or resource.address.removesuffix(
        local_address(resource.address)
    ).removesuffix(":")


def labels_of(resources: Iterable[Resource]) -> dict[str, str]:
    """Return a short name for each address; no two addresses share one.

    The name in the code is used (``api-2`` for ``aws_instance.api[1]``), with the kind of
    resource when the name says nothing or two resources share it, then the deployment, and the
    address as a last resort.
    """
    listed = list(resources)
    found = {r.address: _first_label(r) for r in listed}
    details: tuple[Callable[[Resource], str], ...] = (
        lambda r: noun_of(r.type),
        lambda r: f"in {home}" if (home := _home(r)) else "",
        lambda r: f"({r.address})",
    )
    for detail in details:
        taken: dict[str, list[Resource]] = {}
        for resource in listed:
            taken.setdefault(found[resource.address], []).append(resource)
        for resource in listed:
            label = found[resource.address]
            same = taken[label]
            if len(same) > 1 and sum(not _is_part(r) for r in same) == 1 and not _is_part(resource):
                continue  # the only real thing among them keeps the name
            extra = detail(resource)
            if len({detail(r) for r in same}) == 1:
                continue  # it is the same for all of them, so it tells none apart
            if len(same) > 1 and extra and not label.endswith(extra):
                found[resource.address] = f"{label} {extra}"
    return found


def shown(value: JSONValue) -> str:
    """Return a setting's value for a sentence, short and without quotes."""
    if value is None:
        return "not set"
    if isinstance(value, bool):
        return "on" if value else "off"
    if isinstance(value, float) and value == int(value):
        value = int(value)
    if isinstance(value, str):
        text = re.sub(r"\$\{([^}]*)\}", r"\1", value)
    elif isinstance(value, int | float):
        text = str(value)
    else:
        text = re.sub(r"\$\{([^}]*)\}", r"\1", json.dumps(value, ensure_ascii=False))
    text = " ".join(text.split())
    return text if len(text) <= 60 else text[:57] + "..."


def value_text(value: AttrValue | None) -> str:
    """Return an attribute's value for a sentence."""
    if value is None:
        return "not set"
    if value.is_unknown and value.value is None:
        return "not known"
    return shown(value.value)


def size_of(resource: Resource) -> str:
    """Return what a resource is, for the line under "added": its size and where it runs."""
    parts: list[str] = []
    for key in _SIZES:
        value = resource.attributes.get(key)
        if value is None or value.is_unknown or isinstance(value.value, dict | list):
            continue
        text = shown(value.value)
        parts.append(f"{text} MB" if key == "memory_size" else text)
        break
    sized = bool(parts)
    parts.append(noun_of(resource.type))
    zone = resource.placement.zone.value
    region = resource.placement.region.value
    if isinstance(zone, str):
        parts.append(f"in {zone}")
    elif isinstance(region, str) and region != "global":
        parts.append(f"in {region}")
    text = " ".join(parts)
    return text if sized else text[:1].upper() + text[1:]


_SETTINGS: Final[Mapping[str, tuple[str, str]]] = {
    "retention_in_days": ("{l} kept for longer", "{l} kept for less time"),
    "allocated_storage": ("{l} given more storage", "{l} given less storage"),
    "volume_size": ("{l} given a bigger disk", "{l} given a smaller disk"),
    "disk_size_gb": ("{l} given a bigger disk", "{l} given a smaller disk"),
    "memory_size": ("{l} given more memory", "{l} given less memory"),
    "desired_capacity": ("{l} runs more servers", "{l} runs fewer servers"),
    "min_size": ("{l} keeps more servers", "{l} keeps fewer servers"),
    "max_size": ("{l} may grow further", "{l} may grow less"),
    "desired_count": ("{l} runs more copies", "{l} runs fewer copies"),
    "replicas": ("{l} runs more copies", "{l} runs fewer copies"),
    "node_count": ("{l} runs more nodes", "{l} runs fewer nodes"),
    "num_cache_nodes": ("{l} runs more nodes", "{l} runs fewer nodes"),
    "backup_retention_period": ("Backups of {l} kept for longer", "Backups of {l} kept shorter"),
    "default_ttl": ("{l} keeps files for longer", "{l} keeps files for less time"),
    "iops": ("{l} given more disk speed", "{l} given less disk speed"),
}
_FLAGS: Final[Mapping[str, tuple[str, str]]] = {
    "multi_az": ("{l} now has a standby in a second zone", "{l} no longer has a standby"),
}
_CLASSES: Final = frozenset(
    ("instance_class", "instance_type", "node_type", "vm_size", "size", "machine_type", "sku_name")
)


def setting_words(
    label: str, changes: Iterable[tuple[str, JSONValue, JSONValue]], usd: Decimal | None
) -> str:
    """Return the title of an edit to one resource's settings."""
    for name, before, after in changes:
        leaf = name.rpartition(".")[2].partition("[")[0]
        if leaf in _CLASSES:
            order = _size_order(before, after)
            if order:
                return f"{label} made {'bigger' if order > 0 else 'smaller'}"
            if usd:
                return f"{label} made {'bigger' if usd > 0 else 'smaller'}"
            return f"{label} changed size"
        if leaf in _FLAGS and isinstance(after, bool):
            return _FLAGS[leaf][0 if after else 1].format(l=label)
        a, b = _amount(before), _amount(after)
        if leaf in _SETTINGS and a is not None and b is not None and a != b:
            return _SETTINGS[leaf][0 if b > a else 1].format(l=label)
    return f"{label} changed"


def _size_order(before: JSONValue, after: JSONValue) -> int:
    """Compare two sizes of one family, such as ``db.t3.medium`` and ``db.t3.large``."""
    if not isinstance(before, str) or not isinstance(after, str):
        return 0
    for provider in ("aws", "azure", "gcp"):
        if class_family(provider, before) != class_family(provider, after):
            continue
        a, b = class_rank(provider, before), class_rank(provider, after)
        if a is not None and b is not None and a != b:
            return 1 if b > a else -1
    return 0


def _amount(value: JSONValue) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value)
    try:
        return float(value) if isinstance(value, str) else None
    except ValueError:
        return None


_FOLLOW: Final[tuple[tuple[re.Pattern[str], str, str], ...]] = tuple(
    (re.compile(pattern), more, less)
    for pattern, more, less in (
        (r"allowance|\bfree\b", "More of it is free", "Less of it is free"),
        (r"cross_cloud|between_clouds|inter_cloud", "More data crosses clouds",
         "Less data crosses clouds"),
        (r"cross_az|inter_zone|cross_zone", "More traffic crosses zones",
         "Less traffic crosses zones"),
        (r"cross_region|inter_region", "More traffic crosses regions",
         "Less traffic crosses regions"),
        (r"nat_data|nat\.|data_processed", "{l} sends more through the gateway",
         "{l} sends less through the gateway"),
        (r"internet_egress|data_out|egress|bandwidth", "{l} sends out more data",
         "{l} sends out less data"),
        (r"data_to_origin", "More trips to the origin", "Fewer trips to the origin"),
        (r"ingest", "{l} takes in more", "{l} takes in less"),
        (r"write|put", "{l} gets more writes", "{l} gets fewer writes"),
        (r"read|get", "{l} gets more reads", "{l} gets fewer reads"),
        (r"request|invocation|message|operations", "{l} gets more requests",
         "{l} gets fewer requests"),
        (r"lcu|capacity_units|ncu", "{l} does more work", "{l} does less work"),
        (r"stor|backup|snapshot", "{l} stores more", "{l} stores less"),
        (r"duration|gb_second|compute|cpu|hours", "{l} runs for longer", "{l} runs for less time"),
        (r"iops|io_", "{l} uses its disk more", "{l} uses its disk less"),
    )
)  # fmt: skip


_CAPITALS: Final = frozenset(
    {"nat", "lcu", "ncu", "vpc", "s3", "ebs", "ipv4", "cpu", "az", "iops", "dns", "gb", "ip", "api"}
)


def component_words(component: str) -> str:
    """Return the name of one part of a cost as a person would write it."""
    text = component.rpartition(".")[2].rpartition(":")[2].replace("_", " ")
    words = [w.upper() if w in _CAPITALS else w for w in text.split()]
    joined = " ".join(words)
    return joined[:1].upper() + joined[1:]


_VERBS: Final[Mapping[str, str]] = {
    "{l} sends": "{l} send",
    "{l} takes": "{l} take",
    "{l} gets": "{l} get",
    "{l} does": "{l} do",
    "{l} stores": "{l} store",
    "{l} runs": "{l} run",
    "{l} uses its": "{l} use their",
}


def _for_many(template: str) -> str:
    for one, many in _VERBS.items():
        if template.startswith(one):
            return many + template.removeprefix(one)
    return template


def follow_title(label: str, component: str, usd: Decimal, *, many: bool = False) -> str:
    """Return the title of money that moved on a resource nobody edited."""
    for pattern, more, less in _FOLLOW:
        if pattern.search(component):
            saving = pattern.pattern.startswith("allowance")
            chosen = more if (usd > 0) != saving else less
            return (_for_many(chosen) if many else chosen).format(l=label)
    return f"{label} {'are' if many else 'is'} used {'more' if usd > 0 else 'less'}"


def price_title(what: str, usd: Decimal) -> str:
    """Return the title of a provider's price change."""
    return f"{what} {'costs more' if usd > 0 else 'is cheaper'}"
