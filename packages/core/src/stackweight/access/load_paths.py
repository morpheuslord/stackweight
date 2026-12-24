"""Check the paths the load takes against the stack's network and permission rules.

A definition says the API writes to a queue; the rules may not let it. Each pair of resources
a request passes between is checked, so the evaluation can say which step would fail.

Two kinds of path are read the other way or left out: a consumer asks a queue or a stream for
its messages, so the check is whether the consumer may; and a database copies to its own
standby and replicas inside the provider's network, where the stack's rules do not apply.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Final

from stackweight.access.build import access_map
from stackweight.access.model import PathCheck
from stackweight.graph.build import StackGraph
from stackweight.load.routing import Hop

__all__ = ["load_path_checks"]

_POLLED: Final = (
    *("aws_sqs_queue", "aws_kinesis_stream", "aws_msk_cluster", "azurerm_servicebus_queue"),
    *("azurerm_eventhub_namespace", "azurerm_eventhub", "google_pubsub_subscription"),
    *("cloudflare_queue", "upstash_qstash_topic_v2"),
)
_COPIES: Final = (
    *("aws_db_instance", "aws_rds_cluster_instance", "aws_rds_cluster"),
    *("aws_elasticache_replication_group", "azurerm_postgresql_flexible_server"),
    "google_sql_database_instance",
)


def load_path_checks(graph: StackGraph, hops: Iterable[Hop]) -> list[PathCheck]:
    """Return an answer for each pair of resources the load passes between.

    Args:
        graph: The stack's graph, with the definition's services.
        hops: The hops of the routed load.

    Returns:
        One check per pair that some rule decides, sorted. Pairs no rule in the code speaks
        about are left out.
    """
    pairs: set[tuple[str, str]] = set()
    for hop in hops:
        source, target = graph.resources.get(hop.source), graph.resources.get(hop.target)
        if source is None or target is None:
            continue
        if source.type in _COPIES and target.type == source.type:
            continue
        polled = source.type in _POLLED
        pairs.add((hop.target, hop.source) if polled else (hop.source, hop.target))
    if not pairs:
        return []
    _, checks = access_map(graph, sorted(pairs))
    return [c for c in checks if c.network is not None or c.permission is not None]
