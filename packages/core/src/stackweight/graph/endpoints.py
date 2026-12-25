"""Match the address of a cloud's managed service to the resource that has it.

Settings that were written after the infrastructure was made name a database by the host the
cloud gave it, such as ``shop-db.c9akciq32.ap-south-1.rds.amazonaws.com``. The first part of
that host is the name in the code, so it shows which resource the application calls:

- AWS: RDS (https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/CHAP_CommonTasks.Connect.html),
  ElastiCache, MemoryDB, DocumentDB, Redshift, OpenSearch, MSK and S3;
- Azure: PostgreSQL, MySQL, SQL, Redis, storage, Cosmos DB, Service Bus and Event Hubs;
- Google Cloud: storage buckets. Cloud SQL and Memorystore have plain IP addresses.

A host is linked only when one resource can be meant: the one with that name, or the only
one of its kind when the code gives it no name.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Final

from stackweight.models.resource import Resource

__all__ = ["Endpoints"]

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
        (
            r"([^.]+)\.postgres\.database\.azure\.com",
            (("azurerm_postgresql_flexible_server", "name"), ("azurerm_postgresql_server", "name")),
        ),
        (
            r"([^.]+)\.(?:mysql|mariadb)\.database\.azure\.com",
            (("azurerm_mysql_flexible_server", "name"), ("azurerm_mysql_server", "name")),
        ),
        (r"([^.]+)\.database\.windows\.net", (("azurerm_mssql_server", "name"),)),
        (r"([^.]+)\.redis\.cache\.windows\.net", (("azurerm_redis_cache", "name"),)),
        (
            r"([^.]+)\.(?:blob|file|queue|table|dfs)\.core\.windows\.net",
            (("azurerm_storage_account", "name"),),
        ),
        (
            r"([^.]+)\.(?:documents|mongo\.cosmos)\.azure\.com",
            (("azurerm_cosmosdb_account", "name"),),
        ),
        (
            r"([^.]+)\.servicebus\.windows\.net",
            (("azurerm_servicebus_namespace", "name"), ("azurerm_eventhub_namespace", "name")),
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
