"""The operation vocabulary and the capacity dimensions operations put demand on.

An operation is a unit of infrastructure work that an action causes, such as ``db_write``.
Every operation has an amount kind, which says how amounts are written in a definition:

- ``count``: a plain number per event (``db_write: 2``);
- ``bytes``: a size literal or a number of bytes (``bytes_in: 2KiB``);
- ``ms``: a duration literal or a number of milliseconds (``cpu_ms: 40``).

Each operation turns into demand on one capacity dimension (design section 10.2): rate
operations on ``<op>_per_s``, ``bytes_in`` and ``bytes_out`` on ``network_bps``, ``cpu_ms`` on
``cpu_ms_per_s``, ``memory_mb`` on ``memory_mb`` and ``db_connection`` on ``connections``
(both through concurrency), and ``bytes_stored`` on ``storage_bytes``.

``service_call`` is a request one part of the application makes to another service, inside or
outside the stack. ``scan_bytes`` is data an engine
billed by the terabyte reads to answer a query (Athena, BigQuery): it is not moved over the
network, so it makes no data flow. ``disk_io`` and ``disk_bytes`` are the reads and writes a
machine makes to its volumes, compared with what the volume and the machine sustain.

Custom operations are written ``custom:<name>``; they are counts and put demand on the
dimension ``custom:<name>_per_s``, which is a plain string rather than a :class:`Dimension`.
"""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Final, Literal

__all__ = [
    "CONCURRENCY_OPERATIONS",
    "CUSTOM_PREFIX",
    "DEFAULT_BYTES_EACH",
    "DIMENSION_UNITS",
    "AmountKind",
    "Dimension",
    "Operation",
    "amount_kind",
    "dimension_of",
    "is_operation",
]

type AmountKind = Literal["count", "bytes", "ms"]

CUSTOM_PREFIX: Final = "custom:"
_CUSTOM_NAME: Final = re.compile(r"^[a-z][a-z0-9_]{0,62}$")


class Operation(StrEnum):
    """Infrastructure operations an action can cause (design section 10.1)."""

    API_REQUEST = "api_request"
    DB_READ = "db_read"
    DB_WRITE = "db_write"
    DB_CONNECTION = "db_connection"
    CACHE_READ = "cache_read"
    CACHE_WRITE = "cache_write"
    OBJECT_PUT = "object_put"
    OBJECT_GET = "object_get"
    BYTES_IN = "bytes_in"
    BYTES_OUT = "bytes_out"
    BYTES_STORED = "bytes_stored"
    QUEUE_MESSAGE = "queue_message"
    FUNCTION_INVOCATION = "function_invocation"
    FUNCTION_MS = "function_ms"
    CPU_MS = "cpu_ms"
    MEMORY_MB = "memory_mb"
    PUSH_NOTIFICATION = "push_notification"
    LOG_BYTES = "log_bytes"
    SERVICE_CALL = "service_call"
    SCAN_BYTES = "scan_bytes"
    DISK_IO = "disk_io"
    DISK_BYTES = "disk_bytes"

    @staticmethod
    def custom(name: str) -> str:
        """Return the operation name for the custom operation ``name``.

        Args:
            name: Lower case letters, digits and underscores, starting with a letter.

        Returns:
            ``custom:<name>``.

        Raises:
            ValueError: When ``name`` is not a valid custom operation name.
        """
        if not _CUSTOM_NAME.match(name):
            msg = (
                f"custom operation name {name!r} must be lower case letters, digits and "
                "underscores, starting with a letter"
            )
            raise ValueError(msg)
        return f"{CUSTOM_PREFIX}{name}"


class Dimension(StrEnum):
    """Capacity dimensions that operations put demand on and benchmarks give capacity for."""

    API_REQUEST_PER_S = "api_request_per_s"
    DB_READ_PER_S = "db_read_per_s"
    DB_WRITE_PER_S = "db_write_per_s"
    CACHE_READ_PER_S = "cache_read_per_s"
    CACHE_WRITE_PER_S = "cache_write_per_s"
    OBJECT_PUT_PER_S = "object_put_per_s"
    OBJECT_GET_PER_S = "object_get_per_s"
    QUEUE_MESSAGE_PER_S = "queue_message_per_s"
    FUNCTION_INVOCATION_PER_S = "function_invocation_per_s"
    FUNCTION_MS_PER_S = "function_ms_per_s"
    PUSH_NOTIFICATION_PER_S = "push_notification_per_s"
    LOG_BYTES_PER_S = "log_bytes_per_s"
    SERVICE_CALL_PER_S = "service_call_per_s"
    SCAN_BYTES_PER_S = "scan_bytes_per_s"
    DISK_IO_PER_S = "disk_io_per_s"
    DISK_BYTES_PER_S = "disk_bytes_per_s"
    NETWORK_BPS = "network_bps"
    CPU_MS_PER_S = "cpu_ms_per_s"
    MEMORY_MB = "memory_mb"
    CONNECTIONS = "connections"
    STORAGE_BYTES = "storage_bytes"
    PODS = "pods"
    NODES = "nodes"


_BYTE_OPERATIONS: Final = frozenset(
    {
        Operation.BYTES_IN,
        Operation.BYTES_OUT,
        Operation.BYTES_STORED,
        Operation.LOG_BYTES,
        Operation.SCAN_BYTES,
        Operation.DISK_BYTES,
    }
)
_MS_OPERATIONS: Final = frozenset({Operation.FUNCTION_MS, Operation.CPU_MS})

CONCURRENCY_OPERATIONS: Final = frozenset({Operation.MEMORY_MB, Operation.DB_CONNECTION})
"""Operations whose demand is concurrency (rate x latency) rather than a rate."""

DEFAULT_BYTES_EACH: Final[dict[str, int]] = {
    Operation.DB_READ: 2048,
    Operation.DB_WRITE: 1024,
    Operation.CACHE_READ: 1024,
    Operation.CACHE_WRITE: 1024,
    Operation.QUEUE_MESSAGE: 1024,
    Operation.SERVICE_CALL: 4096,
}
"""Assumed bytes each database, cache and queue call moves, request and answer together.

They apply when a relation gives no ``bytes_each``, so cross-zone transfer and NAT processing
of those calls are priced; the flows they make are marked as assumed. A database read is a
small query and a row or two back (2 KiB); a write, a cache read or write and a queue message
about 1 KiB; a call to another service about 4 KiB. Set ``bytes_each`` on the relation when the
application moves more (large result sets, big cached pages). DynamoDB also counts its request
units from the same size.
"""

_SPECIAL_DIMENSIONS: Final[dict[Operation, Dimension]] = {
    Operation.BYTES_IN: Dimension.NETWORK_BPS,
    Operation.BYTES_OUT: Dimension.NETWORK_BPS,
    Operation.BYTES_STORED: Dimension.STORAGE_BYTES,
    Operation.CPU_MS: Dimension.CPU_MS_PER_S,
    Operation.MEMORY_MB: Dimension.MEMORY_MB,
    Operation.DB_CONNECTION: Dimension.CONNECTIONS,
}

DIMENSION_UNITS: Final[dict[Dimension, str]] = {
    **{d: "ops/s" for d in Dimension if d.value.endswith("_per_s")},
    Dimension.FUNCTION_MS_PER_S: "ms/s",
    Dimension.LOG_BYTES_PER_S: "B/s",
    Dimension.SCAN_BYTES_PER_S: "B/s",
    Dimension.DISK_BYTES_PER_S: "B/s",
    Dimension.NETWORK_BPS: "B/s",
    Dimension.CPU_MS_PER_S: "ms/s",
    Dimension.MEMORY_MB: "MB",
    Dimension.CONNECTIONS: "connections",
    Dimension.STORAGE_BYTES: "B/month",
    Dimension.PODS: "pods",
    Dimension.NODES: "nodes",
}
"""The unit demand and capacity use on each dimension.

``network_bps`` is measured in bytes per second, like every byte amount in a definition;
a benchmark that cites bits per second converts in its ``formula``. ``storage_bytes`` is
growth per month. ``pods`` and ``nodes`` are what a Kubernetes autoscaler has to start for
the load, compared with the most it may start (:mod:`stackweight.load.cluster`).
"""


def limit_words(dimension: str) -> str:
    """Return a dimension in plain words: ``cpu_ms_per_s`` reads "CPU"."""
    if dimension == Dimension.CPU_MS_PER_S:
        return "CPU"
    if dimension == Dimension.NETWORK_BPS:
        return "network traffic"
    words = dimension.removeprefix(CUSTOM_PREFIX)
    name = re.sub(r"_(per_s|mb|bps)$", "", words).replace("_", " ").replace("db ", "database ")
    return f"{name}s per second" if words.endswith("_per_s") and not name.endswith("s") else name


def is_operation(name: str) -> bool:
    """Return whether ``name`` is a known operation or a well-formed custom operation."""
    if name.startswith(CUSTOM_PREFIX):
        return bool(_CUSTOM_NAME.match(name.removeprefix(CUSTOM_PREFIX)))
    return name in Operation.__members__.values()


def amount_kind(operation: str) -> AmountKind:
    """Return how amounts of ``operation`` are written.

    Raises:
        ValueError: When ``operation`` is not an operation.
    """
    if not is_operation(operation):
        msg = f"unknown operation {operation!r}"
        raise ValueError(msg)
    if operation in _BYTE_OPERATIONS:
        return "bytes"
    if operation in _MS_OPERATIONS:
        return "ms"
    return "count"


def dimension_of(operation: str) -> Dimension | str:
    """Return the capacity dimension that ``operation`` puts demand on.

    Returns:
        A :class:`Dimension`, or ``custom:<name>_per_s`` for a custom operation.

    Raises:
        ValueError: When ``operation`` is not an operation.
    """
    if not is_operation(operation):
        msg = f"unknown operation {operation!r}"
        raise ValueError(msg)
    if operation.startswith(CUSTOM_PREFIX):
        return f"{operation}_per_s"
    op = Operation(operation)
    special = _SPECIAL_DIMENSIONS.get(op)
    if special is not None:
        return special
    return Dimension(f"{op.value}_per_s")
