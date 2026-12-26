"""Disks that grow by themselves when they fill up, at the size they have for what is stored.

Each service says when its disk grows and by how much, and none ever gives any back:

- **RDS** with ``max_allocated_storage``: once a tenth or less is free, by 10 GiB or a tenth of what
  there is, whichever is more. **MSK**: the same step for each broker, once the use reaches the
  target of its policy.
- **PostgreSQL on Azure** (flexible servers with ``auto_grow_enabled``): once less is free than 64
  GiB or a share of the disk, the smaller of both; a fifth up to 1 TiB and a tenth from there. The
  disk doubles. It never reaches 4 TiB by itself, because the server has to stop for that; from 8
  TiB on it grows again. A Premium SSD v2 keeps its size.
- **MySQL on Azure** (flexible servers, unless switched off): by 5 GB below 100 GB, once less than a
  tenth is free, and by a twentieth from there, once less than 10 GB is free.
- **Cloud SQL** (unless ``disk_autoresize`` is off): once less is free than 5 GB and a 25th of the
  disk, 25 GB at the most, by that much. On a Hyperdisk: once a twentieth is free or 5 GB, whichever
  is more, by 15% or 5 GB. It stops at ``disk_autoresize_limit``.

A disk that is large enough for what the usage figures store keeps the size in the code.
"""

from __future__ import annotations

import math
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any, Final

from stackweight.catalog.activation import plain_attributes
from stackweight.estimate.inputs import EstimateGraph
from stackweight.estimate.model import UsageMap
from stackweight.graph.broker_storage import STORAGE_MOST, STORAGE_TARGET
from stackweight.models.resource import Resource
from stackweight.models.values import AttrValue, JSONValue, Source
from stackweight.units import NUMBER_TEXT

__all__ = ["STORED_KEY", "Disk", "disk_of", "grown_disks", "grown_size", "grown_to"]

STORED_KEY: Final = "stored_bytes"
_GIB: Final = 1024.0**3
_TIB: Final = 1024.0
_LEAST_GIB: Final = 10.0
"""https://docs.aws.amazon.com/AmazonRDS/latest/UserGuide/USER_PIOPS.Autoscaling.html and
https://docs.aws.amazon.com/msk/latest/developerguide/msk-autoexpand-details.html"""
_SHARE: Final = 0.1
_RDS_FULL: Final = 0.9
_VOLUME: Final = ("broker_node_group_info", "storage_info", "ebs_storage_info", "volume_size")


@dataclass(frozen=True, slots=True)
class Disk:
    """A disk that grows by itself.

    Attributes:
        path: Where the code has its size.
        size: That size, in GiB.
        most: The size it never passes, in GiB.
        fills: Whether so many GiB on a disk of a size make it grow: ``fills(size, stored)``.
        larger: The size after one step.
        unit: What the code counts in, in GiB.
        copies: Disks that share what is stored.
    """

    path: tuple[str, ...]
    size: float
    most: float
    fills: Callable[[float, float], bool]
    larger: Callable[[float], float]
    unit: float = 1.0
    copies: float = 1.0


def grown_to(disk: Disk, stored: float) -> float:
    """Return the size of a disk after it has grown for ``stored`` GiB on it."""
    size = disk.size
    while size < disk.most and disk.fills(size, stored):
        size = min(disk.larger(size), disk.most)
    return size


def _tenth_more(size: float) -> float:
    return size + max(_LEAST_GIB, math.ceil(size * _SHARE))


def _number(value: object) -> float | None:
    if isinstance(value, str) and NUMBER_TEXT.fullmatch(value):  # code may write it as text
        return float(value)
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value) if math.isfinite(value) else None


def _at(value: object, path: tuple[str, ...]) -> object:
    for key in path:
        if isinstance(value, list):
            value = value[0] if value else None
        if not isinstance(value, Mapping):
            return None
        value = value.get(key)
    return value


def _rds(attrs: Mapping[str, Any]) -> Disk | None:
    size, most = (
        _number(attrs.get("allocated_storage")),
        _number(attrs.get("max_allocated_storage")),
    )
    if size is None or most is None:
        return None
    return Disk(("allocated_storage",), size, most, lambda s, on: on >= _RDS_FULL * s, _tenth_more)


def _msk(attrs: Mapping[str, Any]) -> Disk | None:
    most, wanted = _number(attrs.get(STORAGE_MOST)), _number(attrs.get(STORAGE_TARGET))
    size, brokers = _number(_at(attrs, _VOLUME)), _number(attrs.get("number_of_broker_nodes"))
    if size is None or most is None or not wanted or not brokers or wanted < 0:
        return None
    full = wanted / 100
    return Disk(_VOLUME, size, most, lambda s, on: on >= full * s, _tenth_more, copies=brokers)


def _azure_postgres(attrs: Mapping[str, Any]) -> Disk | None:
    # https://learn.microsoft.com/en-us/azure/postgresql/scale/how-to-auto-grow-storage
    size = _number(attrs.get("storage_mb"))
    if size is None or attrs.get("auto_grow_enabled") is not True:
        return None
    if attrs.get("storage_type") == "PremiumV2_LRS":
        return None  # the Terraform provider doesn't allow it there
    size /= 1024

    def fills(size: float, stored: float) -> bool:
        return size - stored < min(64.0, (0.2 if size < _TIB else 0.1) * size)

    most = 32 * _TIB if size >= 8 * _TIB else 2 * _TIB
    return Disk(("storage_mb",), size, most, fills, lambda s: 2 * s, unit=1 / 1024)


def _azure_mysql(attrs: Mapping[str, Any]) -> Disk | None:
    # https://learn.microsoft.com/en-us/azure/mysql/flexible-server/concepts-service-tiers-storage
    if _at(attrs, ("storage", "auto_grow_enabled")) is False:
        return None
    given = _at(attrs, ("storage", "size_gb"))
    size = 20.0 if given is None else _number(given)  # Azure's own least, and the price's
    if size is None:
        return None
    most = (32 if str(attrs.get("sku_name")).startswith("MO_") else 16) * _TIB
    return Disk(
        ("storage", "size_gb"),
        size,
        most,
        lambda s, on: s - on < (s / 10 if s < 100 else 10.0),
        lambda s: s + (5.0 if s < 100 else math.ceil(s / 20)),
    )


_HYPERDISK: Final = re.compile(r"-(c4[ad]?|n4)-", re.IGNORECASE)
"""The machine series of Cloud SQL whose disk is always a Hyperdisk Balanced."""


def _cloud_sql(attrs: Mapping[str, Any]) -> Disk | None:
    # https://docs.cloud.google.com/sql/docs/postgres/instance-settings
    size = _number(_at(attrs, ("settings", "disk_size")))
    if size is None or _at(attrs, ("settings", "disk_autoresize")) is False:
        return None
    tier = str(_at(attrs, ("settings", "tier")))
    limit = _number(_at(attrs, ("settings", "disk_autoresize_limit")))
    most = 3054.0 if tier in ("db-f1-micro", "db-g1-small") else 64 * _TIB
    most = min(limit, most) if limit else most
    path = ("settings", "disk_size")
    if _at(attrs, ("settings", "disk_type")) == "HYPERDISK_BALANCED" or _HYPERDISK.search(tier):
        return Disk(
            path,
            size,
            most,
            lambda s, on: s - on < math.ceil(max(5.0, s * 5 / 100)),
            lambda s: s + math.floor(max(5.0, s * 15 / 100)),
        )

    def step(size: float) -> float:
        return math.floor(min(5 + size / 25, 25.0))

    return Disk(path, size, most, lambda s, on: s - on < step(s), lambda s: s + step(s))


_DISKS: Final[Mapping[str, Callable[[Mapping[str, Any]], Disk | None]]] = {
    "aws_db_instance": _rds,
    "aws_msk_cluster": _msk,
    "azurerm_mysql_flexible_server": _azure_mysql,
    "azurerm_postgresql_flexible_server": _azure_postgres,
    "google_sql_database_instance": _cloud_sql,
}


def disk_of(resource: Resource) -> Disk | None:
    """Return the disk of a resource that grows by itself, or None when it has none."""
    read = _DISKS.get(resource.type)
    found = read(plain_attributes(resource.attributes)) if read is not None else None
    return found if found is not None and found.size > 0 else None


def _put(value: JSONValue, path: tuple[str, ...], size: float) -> JSONValue:
    if not path:
        return size
    if isinstance(value, list):
        return [_put(value[0] if value else None, path, size), *value[1:]]
    own = value if isinstance(value, dict) else {}
    return {**own, path[0]: _put(own.get(path[0]), path[1:], size)}


def grown_size(resource: Resource, stored: float) -> float | None:
    """Return the GiB a disk has grown to for ``stored`` bytes; None when it does not grow."""
    disk = disk_of(resource)
    return None if disk is None else grown_to(disk, stored / (disk.copies * _GIB))


def _grown(resource: Resource, stored: float) -> Resource | None:
    disk = disk_of(resource)
    if disk is None:
        return None
    stored /= disk.copies * _GIB
    grown = grown_to(disk, stored)
    if grown <= disk.size:
        return None
    name, *rest = disk.path
    old = resource.attributes.get(name)
    value = old.value if old is not None else ([] if rest else None)
    changed = AttrValue(
        value=_put(value, tuple(rest), grown / disk.unit),
        source=Source.DERIVED,
        reason=f"it grew from {disk.size:g} GiB for the {stored:,.0f} GiB on it",
    )
    return resource.model_copy(update={"attributes": {**resource.attributes, name: changed}})


def grown_disks(graph: EstimateGraph, usage: UsageMap) -> dict[str, Resource]:
    """Return the resources whose disks are larger than in the code, by address.

    Args:
        graph: The stack.
        usage: The monthly usage with the bytes stored on average.
    """
    out: dict[str, Resource] = {}
    for address, figures in usage.items():
        resource = graph.resources.get(address)
        if resource is None or resource.type not in _DISKS:
            continue
        stored = _number(figures.get(STORED_KEY))
        grown = _grown(resource, stored) if stored else None
        if grown is not None:
            out[address] = grown
    return out
