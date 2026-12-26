"""Resources in the canonical graph and where they are placed."""

from __future__ import annotations

from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field

from stackweight.models.values import AttrValue, Origin
from stackweight.providers import ProviderName, region_code

__all__ = ["NOT_SET", "Placement", "ProviderName", "Resource", "with_region_code"]

NOT_SET: Final = "not set"
"""Reason of a placement the stack says nothing about."""


def _not_set() -> AttrValue:
    return AttrValue.unknown(NOT_SET)


class Placement(BaseModel):
    """Where a resource runs: region, zone, network and subnet, each with provenance."""

    model_config = ConfigDict(extra="forbid")

    region: AttrValue = Field(default_factory=_not_set)
    zone: AttrValue = Field(default_factory=_not_set)
    network_id: AttrValue = Field(default_factory=_not_set)
    subnet_id: AttrValue = Field(default_factory=_not_set)


class Resource(BaseModel):
    """One resource instance in the canonical vocabulary (Terraform type names).

    ``address`` is unique within a stack, for example ``module.app.aws_instance.api[0]``.
    ``deployment`` names the part of the system that declares it, when the stack has several.
    """

    model_config = ConfigDict(extra="forbid")

    address: str
    provider: ProviderName
    type: str
    name: str
    mode: Literal["managed", "data"] = "managed"
    attributes: dict[str, AttrValue]
    placement: Placement = Field(default_factory=Placement)
    conditional: bool = False
    derived_from: str | None = None
    source_ref: Origin | None = None
    deployment: str | None = None


def with_region_code(resource: Resource) -> Resource:
    """Return the resource with the short name of its region: ``westeurope`` for ``West Europe``."""
    region = resource.placement.region
    if not isinstance(region.value, str):
        return resource
    code = region_code(resource.provider, region.value)
    if code == region.value:
        return resource
    placement = resource.placement.model_copy(
        update={"region": region.model_copy(update={"value": code})}
    )
    return resource.model_copy(update={"placement": placement})
