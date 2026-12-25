"""Match the address of a cloud's managed service to the resource that has it.

Settings that were written after the infrastructure was made name a database by the host the
cloud gave it, such as ``shop-db.c9akciq32.ap-south-1.rds.amazonaws.com``. The first part of
that host is the name in the code, so it shows which resource the application calls:

- AWS: RDS (https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/CHAP_CommonTasks.Connect.html),
  ElastiCache, MemoryDB, DocumentDB, Redshift, OpenSearch, MSK and S3;
- Azure builds the address from the resource's own name, in the public zones it documents
  (https://learn.microsoft.com/en-us/azure/private-link/private-endpoint-dns): databases, caches,
  storage, queues, vaults, registries, web apps and more;
- Google Cloud: storage buckets. Cloud SQL and Memorystore have plain IP addresses.

A host is linked only when one resource can be meant: the one with that name, or, for the
settings of a program (:meth:`Endpoints.find`), the only one of its kind when the code gives it
no name.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping
from typing import Final

from stackweight.models.graph import Edge, EdgeKind
from stackweight.models.resource import Resource
from stackweight.models.values import JSONValue

__all__ = ["Endpoints", "host_links"]

_APPS: Final = (
    *("azurerm_linux_web_app", "azurerm_windows_web_app", "azurerm_linux_function_app"),
    *("azurerm_windows_function_app", "azurerm_function_app_flex_consumption"),
    "azurerm_logic_app_standard",
)
_BUSES: Final = (
    *("azurerm_servicebus_namespace", "azurerm_eventhub_namespace", "azurerm_relay_namespace"),
)
_COSMOS: Final = ("azurerm_cosmosdb_account",)
_STORAGE: Final = ("azurerm_storage_account",)
_COGNITIVE: Final = ("azurerm_cognitive_account",)

_AZURE: Final[Mapping[str, tuple[str, ...]]] = {
    "azconfig.io": ("azurerm_app_configuration",),
    "azure-api.net": ("azurerm_api_management",),
    "azurecr.io": ("azurerm_container_registry",),
    "azurewebsites.net": _APPS,
    "cassandra.cosmos.azure.com": _COSMOS,
    "cognitiveservices.azure.com": _COGNITIVE,
    "database.windows.net": ("azurerm_mssql_server",),
    "documents.azure.com": _COSMOS,
    "gremlin.cosmos.azure.com": _COSMOS,
    "mongo.cosmos.azure.com": _COSMOS,
    "mariadb.database.azure.com": ("azurerm_mariadb_server",),
    "mysql.database.azure.com": ("azurerm_mysql_flexible_server", "azurerm_mysql_server"),
    "openai.azure.com": _COGNITIVE,
    "postgres.database.azure.com": (
        "azurerm_postgresql_flexible_server",
        "azurerm_postgresql_server",
    ),
    "redis.cache.windows.net": ("azurerm_redis_cache",),
    "search.windows.net": ("azurerm_search_service",),
    "service.signalr.net": ("azurerm_signalr_service",),
    "servicebus.windows.net": _BUSES,
    "table.cosmos.azure.com": _COSMOS,
    "vault.azure.net": ("azurerm_key_vault",),
    "webpubsub.azure.com": ("azurerm_web_pubsub",),
    **{
        f"{part}.core.windows.net": _STORAGE
        for part in ("blob", "dfs", "file", "queue", "table", "web")
    },
}
"""The end of an address in Azure and the types that may have it, by their name."""
_IN_TEXT: Final = re.compile(
    rf"(?<![\w{{}}-])([\w{{}}-]+)\.({'|'.join(map(re.escape, _AZURE))})(?![\w.-])", re.IGNORECASE
)
_ACCOUNT: Final = re.compile(r"\bAccountName=([\w{}-]+)", re.IGNORECASE)
"""How a storage connection string names its account."""
_REGION: Final = r"[a-z0-9-]+"
_PATTERNS: Final[tuple[tuple[re.Pattern[str], tuple[tuple[str, str], ...]], ...]] = tuple(
    (re.compile(pattern), types)
    for pattern, types in (
        (
            rf"([^.]+)\.proxy-[^.]+\.{_REGION}\.rds\.amazonaws\.com",
            (("aws_db_proxy", "name"),),
        ),
        (
            rf"([^.]+)\.cluster-[^.]+\.{_REGION}\.rds\.amazonaws\.com",
            (("aws_rds_cluster", "cluster_identifier"),),
        ),
        (
            rf"([^.]+)\.[^.]+\.{_REGION}\.rds\.amazonaws\.com",
            (("aws_db_instance", "identifier"), ("aws_rds_cluster_instance", "identifier")),
        ),
        (
            rf"([^.]+)\.(?:cluster-)?[^.]+\.{_REGION}\.docdb\.amazonaws\.com",
            (("aws_docdb_cluster", "cluster_identifier"),),
        ),
        (
            rf"([^.]+)\.[^.]+\.{_REGION}\.redshift\.amazonaws\.com",
            (("aws_redshift_cluster", "cluster_identifier"),),
        ),
        (
            rf"([^.]+)-[a-z0-9]+\.serverless\.{_REGION}\.cache\.amazonaws\.com",
            (("aws_elasticache_serverless_cache", "name"),),
        ),
        (
            rf"(?:master\.|replica\.|clustercfg\.)?([^.]+)\.[^.]+(?:\.[^.]+)?\.{_REGION}"
            r"\.cache\.amazonaws\.com",
            (
                ("aws_elasticache_replication_group", "replication_group_id"),
                ("aws_elasticache_cluster", "cluster_id"),
            ),
        ),
        (
            rf"(?:clustercfg\.)?([^.]+)\.[^.]+\.memorydb\.{_REGION}\.amazonaws\.com",
            (("aws_memorydb_cluster", "name"),),
        ),
        (
            rf"(?:search|vpc)-(.+)-[a-z0-9]+\.{_REGION}\.es\.amazonaws\.com",
            (("aws_opensearch_domain", "domain_name"), ("aws_elasticsearch_domain", "domain_name")),
        ),
        (
            rf"b-[0-9]+\.([^.]+)\.[^.]+\.c[0-9]+\.kafka\.{_REGION}\.amazonaws\.com",
            (("aws_msk_cluster", "cluster_name"),),
        ),
        (
            r"(.+?)\.s3(?:[.-][a-z0-9-]+)?\.amazonaws\.com",
            (("aws_s3_bucket", "bucket"),),
        ),
        *(
            (rf"([^.]+)\.{re.escape(suffix)}", tuple((type_, "name") for type_ in found))
            for suffix, found in _AZURE.items()
        ),
        (r"(.+?)\.storage\.googleapis\.com", (("google_storage_bucket", "name"),)),
    )
)
"""Hosts of managed services: the pattern, and the types and attribute that hold the name."""
_NODE: Final = re.compile(r"-[0-9]{3}$")
"""ElastiCache appends the node to a replication group's name."""


class Endpoints:
    """Finds the resource behind the address of a managed service.

    Args:
        resources: The resources of the stack.
    """

    def __init__(self, resources: Iterable[Resource]) -> None:
        """Index the managed services by type and name."""
        wanted = {type_: attribute for _, types in _PATTERNS for type_, attribute in types}
        self._named: dict[tuple[str, str], list[str]] = {}
        self._nameless: dict[str, list[str]] = {}
        for resource in resources:
            attribute = wanted.get(resource.type)
            if attribute is None or resource.derived_from is not None:
                continue
            value = resource.attributes.get(attribute)
            if value is not None and isinstance(value.value, str):
                key = (resource.type, value.value.lower())
                self._named.setdefault(key, []).append(resource.address)
            else:
                self._nameless.setdefault(resource.type, []).append(resource.address)

    def find(self, host: str) -> str | None:
        """Return the address of the one resource ``host`` belongs to, or ``None``."""
        if not self._named and not self._nameless:
            return None
        lowered = host.lower().rstrip(".")
        for pattern, types in _PATTERNS:
            match = pattern.fullmatch(lowered)
            if match is not None:
                return self._one(match[1], types)
        return None

    def _one(self, name: str, types: tuple[tuple[str, str], ...]) -> str | None:
        for given in dict.fromkeys((name, _NODE.sub("", name))):
            found = [a for type_, _ in types for a in self._named.get((type_, given), ())]
            if found:
                return found[0] if len(found) == 1 else None
        nameless = [a for type_, _ in types for a in self._nameless.get(type_, ())]
        return nameless[0] if len(nameless) == 1 else None

    def within(self, text: str) -> Iterator[str]:
        """Yield the Azure resources whose address, or storage account name, a text holds."""
        for match in _IN_TEXT.finditer(text):
            yield from self._exact(match[1], _AZURE[match[2].lower()])
        for match in _ACCOUNT.finditer(text):
            yield from self._exact(match[1], _STORAGE)

    def _exact(self, name: str, types: tuple[str, ...]) -> Iterator[str]:
        found = [a for type_ in types for a in self._named.get((type_, name.lower()), ())]
        if len(found) == 1:
            yield found[0]


def host_links(resources: Iterable[Resource], known: Iterable[Edge]) -> list[Edge]:
    """Return a link for every host name that is the address of a resource of the stack.

    A name that two resources share is left alone, and so is a pair that is linked already.
    """
    given = list(resources)
    linked = {(e.source, e.target) for e in known}
    endpoints = Endpoints(given)
    out: list[Edge] = []
    for resource in given:
        for attribute, value in resource.attributes.items():
            if attribute == "name":  # a private DNS zone may be called like a server
                continue
            for target in {t for text in _texts(value.value) for t in endpoints.within(text)}:
                if target != resource.address and (resource.address, target) not in linked:
                    linked.add((resource.address, target))
                    out.append(
                        Edge(
                            source=resource.address,
                            target=target,
                            kind=EdgeKind.REFERENCE,
                            attribute=attribute,
                        )
                    )
    return sorted(out, key=lambda e: (e.source, e.target))


def _texts(value: JSONValue) -> Iterator[str]:
    if isinstance(value, str):
        if "." in value or "=" in value:
            yield value
    elif isinstance(value, list):
        for member in value:
            yield from _texts(member)
    elif isinstance(value, dict):
        for member in value.values():
            yield from _texts(member)
