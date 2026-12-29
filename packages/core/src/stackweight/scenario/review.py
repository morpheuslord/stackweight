"""Tell which of the values a stack leaves open matter to its cost or its limits.

A parser lists every value it could not read. Most of them are names, tags, policies and
settings of the application, which no price and no limit depends on. :func:`review` says of each
whether a cost or a capacity model reads it, so a person is asked only for what changes a figure,
and never for a secret.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Final, Literal

from pydantic import Field

from stackweight.catalog.loader import Catalog
from stackweight.estimate.components import ComponentPlan, GroupPlan
from stackweight.hiding.names import is_secret_name
from stackweight.models.parsed_stack import ParsedStack, UnknownRecord
from stackweight.models.resource import Resource

__all__ = ["ReadBy", "ReviewedUnknown", "priced_attributes", "review"]

type ReadBy = Literal["price", "capacity"]

_COUNTS: Final = frozenset({"count", "for_each"})
_PLACES: Final = frozenset({"region", "location", "zone", "availability_zone", "source"})
_CAPACITY: Final = re.compile(
    r"^(?:count|for_each|replicas?|desired_\w+|min_\w+|max_\w+|minimum_\w+|maximum_\w+|cpu|cores"
    r"|memory\w*|timeout|concurrency|instance_(?:type|class|size)|machine_type|node_type|vm_size"
    r"|size|sku\w*|tier|plan|iops|throughput|storage_type|volume_type|allocated_storage"
    r"|engine|shard\w*|partitions?|launch_type|requires_compatibilities|container_definitions"
    r"|containers|template|spec|settings|scaling\w*|autoscal\w*|auto_scal\w*|scale\w*"
    r"|capacity\w*|target_\w+_configuration|step_scaling\w*|schedule\w*|recurrence|user_data"
    r"|launch_template|reserved_concurrent_executions|provisioned\w*|deregistration_delay)$"
)
"""Settings the load engine takes a limit, a count or a time from."""
_CAPACITY_TYPES: Final = re.compile(
    r"autoscal|appautoscaling|scaling_policy|autoscaler|launch_template|launch_configuration"
    r"|target_group|listener|task_definition|resource_quota|limit_range|node_pool|node_group"
)
"""Types without a cost of their own whose settings decide how much something holds."""
_SECRET: Final = re.compile(r"secret|password|passwd|token|credential|private_?key", re.IGNORECASE)


class ReviewedUnknown(UnknownRecord):
    """An unknown value, with what it matters to.

    Attributes:
        read_by: ``price`` when a cost model reads it, ``capacity`` when only a limit or a count
            depends on it, ``None`` when no figure does.
        readers: The resources with a price or a limit that depends on it.
        secret: Whether it is a secret or names one. It is never asked for.
    """

    read_by: ReadBy | None = None
    readers: list[str] = Field(default_factory=list)
    secret: bool = False


def priced_attributes(catalog: Catalog, type_: str) -> frozenset[str] | None:
    """Return the attributes that a type's prices read; ``None`` when nothing prices it.

    Args:
        catalog: The catalog.
        type_: The resource type.
    """
    model = catalog.cost_model(type_)
    rules = [r for r in catalog.hidden_rules() if r.scope == "resource" and type_ in r.applies_to]
    if model is None and not rules:
        return None
    out: set[str] = set()
    plans = []
    if model is not None:
        plans.append(
            GroupPlan(
                [ComponentPlan(c) for c in model.components], None, [g.when for g in model.gaps]
            )
        )
    plans += [GroupPlan([ComponentPlan(c) for c in r.components], r.when) for r in rules]
    for plan in plans:
        out.update(plan.attributes or ())
    return frozenset(out)


class _Reader:
    """Answers what one attribute of a resource matters to."""

    def __init__(self, catalog: Catalog, resources: Iterable[Resource]) -> None:
        self._catalog = catalog
        self._types = {r.address: r.type for r in resources}
        self._priced: dict[str, frozenset[str] | None] = {}

    def _type(self, address: str) -> str:
        found = self._types.get(address)
        if found is not None:
            return found
        return next((p for p in address.split(".") if "_" in p and not p.startswith("module")), "")

    def read_by(self, address: str, attribute: str | None) -> ReadBy | None:
        """Return what ``attribute`` of the resource at ``address`` matters to."""
        type_ = self._type(address)
        if not type_:
            return "price"  # a module whose source is not known: all of it is missing
        if type_ not in self._priced:
            self._priced[type_] = priced_attributes(self._catalog, type_)
        priced = self._priced[type_]
        name = (attribute or "count").removeprefix("placement.").split(".", 1)[0]
        if priced is not None and (name in priced or name in _COUNTS | _PLACES):
            return "price"
        sized = priced is not None or _CAPACITY_TYPES.search(type_) is not None
        return "capacity" if sized and _CAPACITY.match(name) else None


def _strongest(found: Iterable[ReadBy | None]) -> ReadBy | None:
    all_of = set(found)
    return "price" if "price" in all_of else "capacity" if "capacity" in all_of else None


def review(stack: ParsedStack, catalog: Catalog) -> list[ReviewedUnknown]:
    """Return every unknown value of ``stack`` once, with what it matters to.

    An attribute that only waits for a variable is told by the variable. A variable matters as
    much as the most important attribute that reads it.
    """
    reader = _Reader(catalog, stack.resources)
    variables: dict[str, UnknownRecord] = {}
    waiting: dict[str, dict[str, ReadBy | None]] = {}
    attributes: list[ReviewedUnknown] = []
    names = {u.variable for u in stack.unknowns if u.variable is not None and u.address is None}
    for record in stack.unknowns:
        if record.address is None:
            variables.setdefault(record.variable or record.reason, record)
            continue
        if record.address.startswith("data."):
            continue
        read_by = reader.read_by(record.address, record.attribute)
        for name in record.depends_on_vars:
            seen = waiting.setdefault(name, {})
            seen[record.address] = _strongest([seen.get(record.address), read_by])
        if record.fillable and record.depends_on_vars and names.issuperset(record.depends_on_vars):
            continue
        attributes.append(_reviewed(record, read_by, [record.address] if read_by else []))
    told = [
        _reviewed(
            r,
            _of_variable(r, waiting.get(name, {})),
            sorted(a for a, read_by in waiting.get(name, {}).items() if read_by),
        )
        for name, r in variables.items()
    ]
    unique: dict[tuple[str | None, ...], ReviewedUnknown] = {}
    for one in [*told, *attributes]:
        unique.setdefault((one.address, one.attribute, one.variable, one.reason), one)
    return list(unique.values())


def _of_variable(record: UnknownRecord, readers: Mapping[str, ReadBy | None]) -> ReadBy | None:
    if (record.attribute or "").startswith("placement."):
        return "price"  # the region of everything
    return _strongest(readers.values())


def _reviewed(record: UnknownRecord, read_by: ReadBy | None, readers: list[str]) -> ReviewedUnknown:
    name = record.variable or (record.attribute or "").rsplit(".", 1)[-1]
    secret = is_secret_name(name) or _SECRET.search(name) is not None
    return ReviewedUnknown(
        **record.model_dump(exclude={"fillable"}),
        fillable=record.fillable and not secret,
        read_by=None if secret else read_by,
        readers=readers,
        secret=secret,
    )
