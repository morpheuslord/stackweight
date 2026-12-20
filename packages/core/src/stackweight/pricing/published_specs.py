"""Published machine sizes for providers whose price lists carry none.

AWS price rows name the vCPUs and memory of each instance type, so
:class:`~stackweight.pricing.snapshot_source.SnapshotPriceSource` reads AWS sizes from them.
The Azure Retail Prices API and the Cloud Billing Catalog API do not, so Azure VM sizes and
Compute Engine machine types come from data files shipped with the package,
``pricing/data/<provider>/instance_specs.yaml``. Every family in a file names the provider
page its figures were copied from and the day it was read.

Azure size names are matched without regard to case, as Azure does; GCP names are matched as
written (they are lower case).
"""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
from functools import cache
from pathlib import Path
from types import MappingProxyType
from typing import Annotated, Final, Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, ValidationError

from stackweight.pricing.errors import PricingError
from stackweight.pricing.source import InstanceSpec
from stackweight.yamlsafe import YamlLoadError, load_yaml

__all__ = [
    "DATA_DIR",
    "PUBLISHED_PROVIDERS",
    "load_published_specs",
    "published_spec",
    "read_spec_file",
]

DATA_DIR: Final = Path(__file__).with_name("data")
"""Folder holding one ``<provider>/instance_specs.yaml`` per provider."""

PUBLISHED_PROVIDERS: Final = ("azure", "gcp")
"""Providers whose machine sizes come from the data files."""

type _Provider = Literal["azure", "gcp"]


class _Size(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    vcpu: Annotated[int, Field(gt=0)]
    memory_gib: Annotated[float, Field(gt=0)]


class _Family(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    family: Annotated[str, Field(min_length=1)]
    source: HttpUrl
    retrieved: date
    page_updated: date | None = None
    sizes: Annotated[dict[str, _Size], Field(min_length=1)]


class _SpecFile(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    provider: _Provider
    families: Annotated[list[_Family], Field(min_length=1)]


def _key(provider: str, name: str) -> str:
    return name.lower() if provider == "azure" else name


def read_spec_file(path: Path, provider: str) -> dict[str, InstanceSpec]:
    """Read one ``instance_specs.yaml`` file.

    Args:
        path: The file.
        provider: The provider the file must hold sizes for.

    Returns:
        The sizes by machine type name (lower case for Azure).

    Raises:
        PricingError: When the file is not valid, holds another provider's sizes, or lists a
            name twice.
    """
    try:
        parsed = _SpecFile.model_validate(load_yaml(path.read_text(encoding="utf-8")))
    except (ValidationError, YamlLoadError) as exc:
        msg = f"invalid machine size file {path.name}: {exc}"
        raise PricingError(msg) from exc
    if parsed.provider != provider:
        msg = f"{path.name} holds sizes for {parsed.provider}, not {provider}"
        raise PricingError(msg)
    out: dict[str, InstanceSpec] = {}
    for family in parsed.families:
        for name, size in family.sizes.items():
            key = _key(provider, name)
            if key in out:
                msg = f"{path.name}: {name} is listed twice"
                raise PricingError(msg)
            out[key] = InstanceSpec(
                vcpu=size.vcpu, memory_gib=size.memory_gib, network_gbps=None, ebs_mbps=None
            )
    return out


@cache
def load_published_specs(provider: str) -> Mapping[str, InstanceSpec]:
    """Return the shipped sizes for ``provider``; empty for a provider without a file.

    Raises:
        PricingError: When the shipped file is not valid.
    """
    if provider not in PUBLISHED_PROVIDERS:
        return MappingProxyType({})
    return MappingProxyType(read_spec_file(DATA_DIR / provider / "instance_specs.yaml", provider))


def published_spec(provider: str, name: str) -> InstanceSpec | None:
    """Return the published size of machine type ``name``, or ``None`` when not listed."""
    return load_published_specs(provider).get(_key(provider, name))
