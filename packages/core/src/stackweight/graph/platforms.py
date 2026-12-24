"""Fill in what the catalog needs from hosted platforms' own ways of writing things.

Platforms name sizes and regions in their own words: Supabase takes ``2xlarge`` and prices
``2XL``, and an Atlas cluster keeps its tier three levels down. :func:`complete_platform`
adds the plain attributes the cost models read (marked derived, or assumed where the code
leaves the value open) and the region the resource runs in. Nothing the code set is changed.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator, Mapping
from typing import Any, Final

from stackweight.catalog.activation import plain_value
from stackweight.graph.hosting import atlas_region
from stackweight.models.resource import Resource
from stackweight.models.values import AttrValue, JSONValue, Source, Unknown

__all__ = ["complete_platform"]

type _Values = dict[str, AttrValue]
type _Nodes = tuple[object, object, object, object]
"""Cloud, region, tier and node count of one group of an Atlas cluster's nodes."""

_SUPABASE_SIZES: Final = {
    "nano": "Micro",  # a Nano project on a paid plan is billed as Micro
    "micro": "Micro",
    "small": "Small",
    "medium": "Medium",
    "large": "Large",
    "xlarge": "XL",
}
_SNOWFLAKE_CREDITS: Final = {
    "XSMALL": 1,
    "SMALL": 2,
    "MEDIUM": 4,
    "LARGE": 8,
    "XLARGE": 16,
    "XXLARGE": 32,
    "X2LARGE": 32,
    "XXXLARGE": 64,
    "X3LARGE": 64,
    "X4LARGE": 128,
    "X5LARGE": 256,
    "X6LARGE": 512,
}
_DATABRICKS_UNITS: Final = {
    "2X-Small": 4,
    "X-Small": 6,
    "Small": 12,
    "Medium": 24,
    "Large": 40,
    "X-Large": 80,
    "2X-Large": 144,
    "3X-Large": 272,
    "4X-Large": 528,
}
_ATLAS_STORAGE_GB: Final = {
    "M10": 10,
    "M20": 20,
    "M30": 40,
    "M40": 80,
    "M50": 160,
    "M60": 320,
    "M80": 750,
    "M140": 1000,
    "M200": 1500,
    "M300": 2000,
    "M400": 3000,
    "M700": 4000,
}
_ATLAS_CLOUDS: Final = {"AWS": "aws", "AZURE": "azure", "GCP": "gcp"}
_NEON_DEFAULT_CU: Final = 0.25
_ATLAS_SET: Final = 3
"""Atlas prices a cluster tier per three nodes."""


def _attr(resource: Resource, name: str) -> object:
    value = resource.attributes.get(name)
    return plain_value(value) if value is not None else None


def _tree(resource: Resource, name: str) -> object:
    """Return a nested value with whatever is known of it; the unknown parts are ``None``."""
    value = resource.attributes.get(name)
    if value is not None and value.is_unknown and isinstance(value.value, list | dict):
        return _without_references(value.value)
    return _attr(resource, name)


def _without_references(value: JSONValue) -> JSONValue:
    if isinstance(value, list):
        return [_without_references(v) for v in value]
    if isinstance(value, dict):
        return {k: _without_references(v) for k, v in value.items()}
    return None if isinstance(value, str) and "${" in value else value


def _derived(value: JSONValue) -> AttrValue:
    return AttrValue(value=value, source=Source.DERIVED)


def _assumed(value: JSONValue, reason: str) -> AttrValue:
    return AttrValue(value=value, source=Source.ASSUMED, reason=reason)


def _unknown(value: Unknown) -> AttrValue:
    return AttrValue.unknown(value.reason_text())


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _supabase(resource: Resource) -> _Values:
    size = _attr(resource, "instance_size")
    if isinstance(size, Unknown):
        return {"compute_size": _unknown(size)}
    if size is None:
        return {"compute_size": _assumed("Micro", "Micro is the size paid projects start on")}
    text = str(size).lower()
    return {"compute_size": _derived(_SUPABASE_SIZES.get(text, text.replace("xlarge", "XL")))}


def _neon(resource: Resource) -> _Values:
    found = _attr(resource, "autoscaling_limit_min_cu")
    for name in ("default_endpoint_settings", "primary_compute"):
        for block in _blocks(_tree(resource, name)):
            found = block.get("autoscaling_limit_min_cu", found)
    if isinstance(found, Unknown):
        return {"min_compute_units": _unknown(found)}
    size = _number(found)
    if size is None:
        reason = "0.25 compute units is the smallest size and the default minimum"
        return {"min_compute_units": _assumed(_NEON_DEFAULT_CU, reason)}
    return {"min_compute_units": _derived(size)}


def _blocks(value: object) -> list[Mapping[str, Any]]:
    """Return nested blocks written as a list, a single object or a map of objects."""
    if isinstance(value, Mapping):
        return [value]
    if isinstance(value, list):
        return [v for v in value if isinstance(v, Mapping)]
    return []


def _atlas_nodes(resource: Resource) -> Iterator[_Nodes]:
    """Yield ``(cloud, region, size, node count)`` for each group of nodes, times shards."""
    for spec in _blocks(_tree(resource, "replication_specs")):
        shards = _number(spec.get("num_shards")) or 1.0
        for config in _blocks(spec.get("region_configs")):
            cloud = config.get("backing_provider_name") or config.get("provider_name")
            for kind in ("electable_specs", "read_only_specs", "analytics_specs"):
                for nodes in _blocks(config.get(kind)):
                    count = nodes.get("node_count")
                    if isinstance(count, Unknown):
                        yield cloud, config.get("region_name"), nodes.get("instance_size"), count
                        continue
                    number = _number(count)
                    if number is None:
                        number = float(_ATLAS_SET) if kind == "electable_specs" else 0.0
                    if number:
                        size = nodes.get("instance_size")
                        yield cloud, config.get("region_name"), size, number * shards


def _atlas(resource: Resource) -> _Values:
    if resource.type == "mongodbatlas_cluster":
        cloud = _attr(resource, "backing_provider_name") or _attr(resource, "provider_name")
        shards = _number(_attr(resource, "num_shards")) or 1.0
        copies = _number(_attr(resource, "replication_factor")) or float(_ATLAS_SET)
        size = _attr(resource, "provider_instance_size_name")
        place = _attr(resource, "provider_region_name")
        groups: list[_Nodes] = [(cloud, place, size, shards * copies)]
        kinds = {str(_attr(resource, "provider_name"))}
    else:
        specs = _tree(resource, "replication_specs")
        if isinstance(specs, Unknown):
            return _atlas_unknown(specs)
        groups = list(_atlas_nodes(resource))
        kinds = {
            str(c.get("provider_name"))
            for s in _blocks(specs)
            for c in _blocks(s.get("region_configs"))
        }
    if "FLEX" in kinds or "TENANT" in kinds:
        out = _atlas_place(resource, groups)
        kind = "flex" if "FLEX" in kinds else "free"
        return {**out, **_atlas_kind(kind)}
    for cloud, _, size, count in groups:
        for value in (cloud, size, count):
            if value is None or isinstance(value, Unknown):
                reason = "the cluster's cloud, tier or node count is not known"
                return _atlas_unknown(value if isinstance(value, Unknown) else Unknown.of(reason))
    if not groups:
        return _atlas_unknown(Unknown.of("the cluster names no nodes"))
    first = groups[0]
    if any((g[0], g[2]) != (first[0], first[2]) for g in groups):
        return _atlas_unknown(Unknown.of("nodes of different tiers or clouds in one cluster"))
    nodes = sum(g[3] for g in groups if isinstance(g[3], float))
    size = str(first[2])
    disk = _number(_attr(resource, "disk_size_gb")) or 0.0
    extra = max(0.0, disk - _ATLAS_STORAGE_GB.get(size, 0))
    return {
        **_atlas_place(resource, groups),
        "cluster_kind": _derived("dedicated"),
        "instance_size": _derived(size),
        "node_sets": _derived(nodes / _ATLAS_SET),
        "extra_storage_gb": _derived(extra if disk else 0.0),
    }


def _atlas_kind(kind: str) -> _Values:
    zero = _derived(0.0)
    return {
        "cluster_kind": _derived(kind),
        "instance_size": _derived(kind),
        "node_sets": zero,
        "extra_storage_gb": zero,
    }


def _atlas_unknown(reason: Unknown) -> _Values:
    names = ("cluster_kind", "cloud_provider", "instance_size", "node_sets", "extra_storage_gb")
    return {name: _unknown(reason) for name in names}


def _atlas_place(resource: Resource, groups: list[_Nodes]) -> _Values:
    cloud_name, region = (groups[0][0], groups[0][1]) if groups else (None, None)
    if resource.type == "mongodbatlas_flex_cluster":
        for settings in _blocks(_tree(resource, "provider_settings")):
            cloud_name, region = settings.get("backing_provider_name"), settings.get("region_name")
    cloud = _ATLAS_CLOUDS.get(str(cloud_name))
    if cloud is None:
        return {}
    out = {"cloud_provider": _derived(cloud)}
    if isinstance(region, str):
        found = atlas_region(cloud, region)
        if found is not None:
            out["region"] = _derived(found)
    return out


def _atlas_flex(resource: Resource) -> _Values:
    return _atlas_place(resource, [])


def _upstash(resource: Resource) -> _Values:
    plan = _attr(resource, "plan")
    replicas = _attr(resource, "read_regions")
    count = len(replicas) + 1 if isinstance(replicas, list) else 1
    out = {"replica_count": _derived(count)}
    if isinstance(plan, Unknown):
        return {**out, "fixed_tier": _unknown(plan)}
    match = re.fullmatch(r"fixed_(\d+)(mb|gb)", str(plan or "").lower())
    if match:
        return {**out, "fixed_tier": _derived(f"{match[1]}{match[2].upper()}")}
    if plan is None:
        return {**out, "fixed_tier": _assumed("", "pay as you go is the plan without another")}
    return {**out, "fixed_tier": _derived("")}


def _by_size(
    attribute: str, sizes: Mapping[str, int], default: str, name: str
) -> Callable[[Resource], _Values]:
    def fill(resource: Resource) -> _Values:
        size = _attr(resource, attribute)
        if isinstance(size, Unknown):
            return {name: _unknown(size)}
        if size is None:
            return {name: _assumed(sizes[default], f"{default} is the size without another")}
        units = sizes.get(str(size))
        if units is None:
            units = sizes.get(str(size).upper().replace("-", "").replace("_", ""))
        if units is None:
            return {name: AttrValue.unknown(f"no published units for size {size}")}
        return {name: _derived(units)}

    return fill


_FILL: Final[Mapping[str, Callable[[Resource], _Values]]] = {
    "supabase_project": _supabase,
    "neon_project": _neon,
    "neon_endpoint": _neon,
    "mongodbatlas_advanced_cluster": _atlas,
    "mongodbatlas_cluster": _atlas,
    "mongodbatlas_flex_cluster": _atlas_flex,
    "upstash_redis_database": _upstash,
    "snowflake_warehouse": _by_size(
        "warehouse_size", _SNOWFLAKE_CREDITS, "XSMALL", "credits_per_hour"
    ),
    "databricks_sql_endpoint": _by_size(
        "cluster_size", _DATABRICKS_UNITS, "Medium", "units_per_hour"
    ),
}


def complete_platform(resource: Resource) -> Resource:
    """Return ``resource`` with the attributes its platform's cost model reads filled in."""
    fill = _FILL.get(resource.type)
    if fill is None or resource.mode == "data":
        return resource
    values = fill(resource)
    region = values.pop("region", None)
    update: dict[str, object] = {}
    added = {name: value for name, value in values.items() if name not in resource.attributes}
    if added:
        update["attributes"] = {**resource.attributes, **added}
    if region is not None and resource.placement.region.is_unknown:
        update["placement"] = resource.placement.model_copy(update={"region": region})
    return resource.model_copy(update=update) if update else resource
