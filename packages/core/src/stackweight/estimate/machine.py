"""The size of the machine a resource names, for expressions that count vCPUs or memory."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from stackweight.models.resource import Resource
from stackweight.models.values import Unknown
from stackweight.pricing.source import PriceSource

__all__ = ["INSTANCE_TYPE_ATTRIBUTES", "machine_spec", "machine_type_name"]

INSTANCE_TYPE_ATTRIBUTES: Mapping[str, tuple[str, ...]] = {
    # instance_class: RDS; node_type: ElastiCache.
    "aws": ("instance_type", "instance_class", "node_type"),
    "azure": ("size", "sku", "vm_size", "default_node_pool.vm_size", "sku.name"),
    # settings.tier: Cloud SQL. The others: GKE pools, reservations, notebooks, workstations and
    # the machines of Vertex AI.
    "gcp": (
        "machine_type",
        "settings.tier",
        "node_config.machine_type",
        "specific_reservation.instance_properties.machine_type",
        "gce_setup.machine_type",
        "host.gce_instance.machine_type",
        "specific_sku_properties.instance_properties.machine_type",
        "machine_spec.machine_type",
        "dedicated_resources.machine_spec.machine_type",
        "deploy_config.dedicated_resources.machine_spec.machine_type",
        "job_spec.worker_pool_specs.machine_spec.machine_type",
        "resource_pools.machine_spec.machine_type",
        "custom_environment_spec.machine_spec.machine_type",
    ),
}
"""Attributes that name a machine type, read to look up ``spec`` for component expressions.

A dotted name is a path into nested blocks; a block given as a list is read at index 0, so
``settings.tier`` reads ``settings[0].tier``. The first name that is set wins.
"""


def machine_type_name(provider: str, attrs: Mapping[str, Any]) -> str | Unknown | None:
    """Return the machine type a resource names, from its plain attribute values.

    Args:
        provider: The resource's provider.
        attrs: Attribute values as :func:`~stackweight.catalog.activation.plain_attributes`
            returns them.

    Returns:
        The first name in :data:`INSTANCE_TYPE_ATTRIBUTES` that holds text, the ``Unknown`` met
        on the way to it, or ``None`` when no such attribute is set.
    """
    for name in INSTANCE_TYPE_ATTRIBUTES.get(provider, ()):
        value = _at_path(attrs, name.split("."))
        if isinstance(value, Unknown | str):
            return value
    return None


def _at_path(value: object, path: list[str]) -> object:
    for key in path:
        if isinstance(value, list):
            value = value[0] if value else None
        if isinstance(value, Unknown):
            return value
        if not isinstance(value, Mapping):
            return None
        value = value.get(key)
    return value


def machine_spec(
    prices: PriceSource, resource: Resource, attrs: Mapping[str, Any], region: object
) -> dict[str, Any] | Unknown:
    """Return the published size of the machine ``resource`` names, as ``spec`` in expressions.

    ``attrs`` are its plain attribute values and ``region`` its region or why it is not known.
    """
    if not isinstance(region, str):
        return region if isinstance(region, Unknown) else Unknown.of("region not known")
    value = machine_type_name(resource.provider, attrs)
    if value is None:
        return Unknown.of(f"{resource.type} names no machine type")
    if isinstance(value, Unknown):
        return value
    spec = prices.instance_spec(resource.provider, value, region)
    if spec is None:
        return Unknown.of(f"no published size for {value} in {region}")
    return spec.model_dump()
