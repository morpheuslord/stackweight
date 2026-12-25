"""What makes a declared resource one particular real thing: its name where names are unique.

A bucket name belongs to one bucket in the world, a queue name to one queue in an account and
region, a virtual network name to one network in a resource group. :func:`identities` gives those
names, so two declarations of the same thing can be recognised, across frameworks too. A name
the code leaves out, one that is not known, and a word everybody uses (``main``, ``default``)
are no evidence.
"""

from __future__ import annotations

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Final, Literal

from stackweight.hiding.values import HIDDEN
from stackweight.models.resource import Resource
from stackweight.models.values import AttrValue, Source
from stackweight.providers import canonical_type

__all__ = ["Identity", "Scope", "account_of", "identities", "same_scope", "text_of"]

type Scope = Literal["global", "region", "account", "project", "group", "cluster"]
"""How far a name is unique: everywhere, in an account's region, in an account, in a Google
Cloud project, in an Azure resource group, or in a Kubernetes cluster and namespace."""


@dataclass(frozen=True, slots=True)
class Identity:
    """A name that stands for one real thing.

    Attributes:
        family: The kind of thing, the same for types that declare the same one.
        value: The name, id or ARN.
        scope: How far it is unique.
        place: What narrows it down: a region, a resource group, a namespace. Empty when that
            is not known.
        noun: The kind in plain words.
    """

    family: str
    value: str
    scope: Scope
    place: str
    noun: str


_FAMILIES: Final[Mapping[str, tuple[str, Scope, str, tuple[str, ...]]]] = {
    "aws_s3_bucket": ("s3", "global", "bucket", ("bucket",)),
    "aws_sqs_queue": ("sqs", "region", "queue", ("name",)),
    "aws_sns_topic": ("sns", "region", "topic", ("name",)),
    "aws_dynamodb_table": ("dynamodb", "region", "table", ("name",)),
    "aws_kinesis_stream": ("kinesis", "region", "stream", ("name",)),
    "aws_kinesis_firehose_delivery_stream": ("firehose", "region", "delivery stream", ("name",)),
    "aws_lambda_function": ("lambda", "region", "function", ("function_name",)),
    "aws_db_instance": ("rds", "region", "database", ("identifier",)),
    "aws_rds_cluster": ("rds_cluster", "region", "database cluster", ("cluster_identifier",)),
    "aws_rds_cluster_instance": ("rds", "region", "database", ("identifier",)),
    "aws_elasticache_cluster": ("elasticache", "region", "cache", ("cluster_id",)),
    "aws_elasticache_replication_group": (
        "elasticache_group", "region", "cache", ("replication_group_id",)),
    "aws_opensearch_domain": ("opensearch", "region", "search domain", ("domain_name",)),
    "aws_elasticsearch_domain": ("opensearch", "region", "search domain", ("domain_name",)),
    "aws_cloudwatch_log_group": ("log_group", "region", "log group", ("name",)),
    "aws_eks_cluster": ("eks", "region", "Kubernetes cluster", ("name",)),
    "aws_ecs_cluster": ("ecs", "region", "container cluster", ("name",)),
    "aws_ecr_repository": ("ecr", "region", "image registry", ("name",)),
    "aws_lb": ("lb", "region", "load balancer", ("name",)),
    "aws_alb": ("lb", "region", "load balancer", ("name",)),
    "aws_lb_target_group": ("target_group", "region", "target group", ("name",)),
    "aws_autoscaling_group": ("asg", "region", "autoscaling group", ("name",)),
    "aws_launch_template": ("launch_template", "region", "launch template", ("name",)),
    "aws_secretsmanager_secret": ("secret", "region", "secret", ("name",)),
    "aws_ssm_parameter": ("ssm", "region", "parameter", ("name",)),
    "aws_iam_role": ("iam_role", "account", "role", ("name",)),
    "aws_iam_policy": ("iam_policy", "account", "policy", ("name",)),
    "aws_iam_user": ("iam_user", "account", "user", ("name",)),
    "aws_kms_alias": ("kms_alias", "region", "key alias", ("name",)),
    "aws_db_subnet_group": ("db_subnet_group", "region", "subnet group", ("name",)),
    "aws_msk_cluster": ("msk", "region", "Kafka cluster", ("cluster_name",)),
    "aws_redshift_cluster": ("redshift", "region", "warehouse", ("cluster_identifier",)),
    "aws_efs_file_system": ("efs", "region", "file system", ("creation_token",)),
    "aws_sfn_state_machine": ("sfn", "region", "workflow", ("name",)),
    "aws_cognito_user_pool": ("cognito", "region", "user pool", ()),
    "azurerm_resource_group": ("az_group", "account", "resource group", ("name",)),
    "azurerm_storage_account": ("az_storage", "global", "storage account", ("name",)),
    "azurerm_cosmosdb_account": ("az_cosmos", "global", "database account", ("name",)),
    "azurerm_key_vault": ("az_vault", "global", "key vault", ("name",)),
    "azurerm_container_registry": ("az_acr", "global", "image registry", ("name",)),
    "azurerm_linux_web_app": ("az_site", "global", "web app", ("name",)),
    "azurerm_windows_web_app": ("az_site", "global", "web app", ("name",)),
    "azurerm_linux_function_app": ("az_site", "global", "function app", ("name",)),
    "azurerm_windows_function_app": ("az_site", "global", "function app", ("name",)),
    "azurerm_mssql_server": ("az_sql", "global", "database server", ("name",)),
    "azurerm_postgresql_flexible_server": ("az_pg", "global", "database server", ("name",)),
    "azurerm_mysql_flexible_server": ("az_mysql", "global", "database server", ("name",)),
    "azurerm_redis_cache": ("az_redis", "global", "cache", ("name",)),
    "azurerm_servicebus_namespace": ("az_bus", "global", "message bus", ("name",)),
    "azurerm_eventhub_namespace": ("az_hub", "global", "event hub", ("name",)),
    "azurerm_kubernetes_cluster": ("aks", "group", "Kubernetes cluster", ("name",)),
    "azurerm_virtual_network": ("az_vnet", "group", "network", ("name",)),
    "azurerm_linux_virtual_machine": ("az_vm", "group", "server", ("name",)),
    "azurerm_windows_virtual_machine": ("az_vm", "group", "server", ("name",)),
    "azurerm_public_ip": ("az_ip", "group", "public IP", ("name",)),
    "azurerm_nat_gateway": ("az_nat", "group", "NAT gateway", ("name",)),
    "azurerm_lb": ("az_lb", "group", "load balancer", ("name",)),
    "azurerm_application_gateway": ("az_gw", "group", "gateway", ("name",)),
    "google_storage_bucket": ("gcs", "global", "bucket", ("name",)),
    "google_pubsub_topic": ("pubsub", "project", "topic", ("name",)),
    "google_pubsub_subscription": ("pubsub_sub", "project", "subscription", ("name",)),
    "google_sql_database_instance": ("cloudsql", "project", "database", ("name",)),
    "google_container_cluster": ("gke", "project", "Kubernetes cluster", ("name",)),
    "google_compute_network": ("gcp_net", "project", "network", ("name",)),
    "google_compute_instance": ("gce", "project", "server", ("name",)),
    "google_cloud_run_v2_service": ("run", "project", "service", ("name",)),
    "google_cloudfunctions2_function": ("gcf", "project", "function", ("name",)),
    "google_redis_instance": ("memorystore", "project", "cache", ("name",)),
    "google_bigquery_dataset": ("bigquery", "project", "dataset", ("dataset_id",)),
    "cloudflare_zone": ("cf_zone", "global", "zone", ("zone", "name")),
    "cloudflare_r2_bucket": ("r2", "account", "bucket", ("name",)),
}  # fmt: skip

_COMMON: Final = frozenset(
    {"main", "default", "this", "app", "application", "web", "api", "db", "database", "test"}
    | {"example", "primary", "vpc", "cluster", "network", "server", "service", "cache", "redis"}
    | {"worker", "backend", "frontend", "prod", "production", "staging", "dev", "public"}
    | {"private", "internal", "shared", "common", "base", "core", "infra", "my-app", "myapp"}
)
"""Names so usual that two teams pick them without meaning the same thing."""

_ARN: Final = re.compile(r"arn:aws[a-z-]*:([a-z0-9-]+):([a-z0-9-]*):(\d{12})?:([^\s\"']+)")
_AZURE_ID: Final = re.compile(r"^/subscriptions/[^/]+/resourceGroups/[^/]+/providers/\S+", re.I)
_CLOUD_ID: Final = re.compile(
    r"^(?:vpc|subnet|sg|i|vol|nat|igw|eipalloc|rtb|fs|ami|lt|tgw|vpce)-[0-9a-f]{8,17}$"
)


def text_of(value: AttrValue | None) -> str | None:
    """Return a setting's text when the whole of it is known."""
    if value is None or value.is_unknown or not isinstance(value.value, str):
        return None
    text = value.value.strip()
    return text if text and "${" not in text and HIDDEN not in text else None


def _place(resource: Resource, scope: Scope) -> str:
    if scope == "region":
        region = resource.placement.region.value
        return region if isinstance(region, str) else ""
    if scope == "group":
        return (text_of(resource.attributes.get("resource_group_name")) or "").lower()
    if scope == "project":
        return text_of(resource.attributes.get("project")) or ""
    return ""


def _kubernetes(resource: Resource) -> Iterator[Identity]:
    name = text_of(resource.attributes.get("name"))
    space = text_of(resource.attributes.get("namespace"))
    metadata = resource.attributes.get("metadata")
    block = metadata.value if metadata is not None else None
    if isinstance(block, list) and block:
        block = block[0]
    if isinstance(block, dict):
        found, inside = block.get("name"), block.get("namespace")
        name = name or (found if isinstance(found, str) and "${" not in found else None)
        space = space or (inside if isinstance(inside, str) and "${" not in inside else None)
    if name:
        family = re.sub(r"_v\d+$", "", resource.type)
        noun = family.removeprefix("kubernetes_").replace("_", " ")
        yield Identity(family, f"{space or 'default'}/{name}", "cluster", "", noun)


def identities(resource: Resource, *, common: bool = False) -> Iterator[Identity]:
    """Yield the names that stand for the real thing a resource declares, the surest first.

    Args:
        resource: The resource, declared or looked up by a data source.
        common: Also yield names that are usual words, for comparing versions of one system.
    """
    for key in ("arn", "id", "self_link"):
        text = text_of(resource.attributes.get(key))
        if text and (_ARN.fullmatch(text) or _AZURE_ID.match(text) or _CLOUD_ID.match(text)):
            noun = resource.type.partition("_")[2].replace("_", " ")
            yield Identity("id", text.lower(), "global", "", noun)
    kind = canonical_type(resource.type)
    if kind.startswith("kubernetes_"):
        yield from _kubernetes(resource)
        return
    known = _FAMILIES.get(kind)
    if known is None:
        return
    family, scope, noun, names = known
    for name in names:
        value = resource.attributes.get(name)
        text = text_of(value)
        if text is None or value is None or value.source in (Source.ASSUMED, Source.HIDDEN):
            continue
        plain = text.lower().strip("/")
        if scope != "global" and not common and plain in _COMMON:
            continue
        yield Identity(family, text, scope, _place(resource, scope), noun)
        return


def account_of(resource: Resource) -> str | None:
    """Return the AWS account a resource names itself in, when one of its settings says so."""
    for key in (
        "arn",
        "account_id",
        "owner_id",
        "role",
        "role_arn",
        "execution_role_arn",
        "iam_role",
    ):
        text = text_of(resource.attributes.get(key))
        if text is None:
            continue
        found = _ARN.search(text)
        if found is not None and found[3]:
            return found[3]
        if re.fullmatch(r"\d{12}", text):
            return text
    return None


def same_scope(a: Identity, b: Identity) -> bool:
    """Whether two identities name the same thing: same kind, name and place.

    A place that one side does not know rules nothing out.
    """
    if (a.family, a.value) != (b.family, b.value):
        return False
    return not a.place or not b.place or a.place == b.place
