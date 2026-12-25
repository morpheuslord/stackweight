"""Published machine sizes for providers whose price lists carry none.

AWS price rows name the vCPUs and memory of each instance type, so
:class:`~stackweight.pricing.snapshot_source.SnapshotPriceSource` reads AWS sizes from them.
The Azure Retail Prices API and the Cloud Billing Catalog API do not, so Azure VM sizes and
Compute Engine machine types come from data files shipped with the package,
``pricing/data/<provider>/instance_specs.yaml``. Every family in a file names the provider
page its figures were copied from and the day it was read.

Azure size names are matched without regard to case, as Azure does; GCP names are matched as
written (they are lower case).

Cloud SQL custom tiers and Compute Engine custom machine types need no file: their name carries
the size (see :func:`cloud_sql_custom_spec` and :func:`custom_machine_spec`).
"""

from __future__ import annotations

import re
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
    "cloud_sql_custom_spec",
    "custom_machine_spec",
    "load_published_specs",
    "published_spec",
    "read_spec_file",
]

DATA_DIR: Final = Path(__file__).with_name("data")
"""Folder holding one ``<provider>/instance_specs.yaml`` per provider."""

PUBLISHED_PROVIDERS: Final = ("azure", "gcp")
"""Providers whose machine sizes come from the data files."""

type _Provider = Literal["azure", "gcp"]

# Cloud SQL Enterprise edition custom machine types are named db-custom-{CPUs}-{Memory}, as
# "Choose a machine series" states (https://docs.cloud.google.com/sql/docs/mysql/machine-series-overview,
# read 2026-12-21). The memory part is in MB, where Cloud SQL counts 1 GB as 1024 MB: "Create
# instances" (https://docs.cloud.google.com/sql/docs/postgres/create-instance) gives the tier
# db-custom-2-7680 for two vCPUs with --memory=7680MB, and a minimum of "3.75 GB (3840 MB)".
# Only that exact form is read; N4 names (db-custom-N4-...) and any suffix are left out.
_CLOUD_SQL_CUSTOM: Final = re.compile(r"db-custom-([1-9][0-9]*)-([1-9][0-9]*)")
_MIB_PER_GIB: Final = 1024

# Compute Engine custom machine types are named [SERIES-]custom-{vCPUs}-{memory in MB}, with
# -ext for extended memory; N1 names have no series, as "Create a VM with a custom machine
# type" states (https://docs.cloud.google.com/compute/docs/instances/creating-instance-with-custom-machine-type,
# read 2026-12-25). The shared-core E2 forms (e2-custom-micro-1024) name a size in place of the
# vCPUs, and a guest sees two.
_CUSTOM_MACHINE: Final = re.compile(
    r"(?:(?:n2|n2d|n4|n4a|n4d|e2|g2)-)?custom-([1-9][0-9]*)-([1-9][0-9]*)(?:-ext)?"
)
_CUSTOM_SHARED: Final = re.compile(r"e2-custom-(?:micro|small|medium)-([1-9][0-9]*)")
_SHARED_CORE_VCPUS: Final = 2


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


def cloud_sql_custom_spec(name: str) -> InstanceSpec | None:
    """Read the size from a Cloud SQL custom tier name such as ``db-custom-2-7680``.

    Args:
        name: The tier, ``db-custom-<vCPUs>-<memory in MB>``.

    Returns:
        The vCPUs and memory the name states, or ``None`` when ``name`` is not in that form.
    """
    match = _CLOUD_SQL_CUSTOM.fullmatch(name)
    if match is None:
        return None
    return InstanceSpec(
        vcpu=int(match[1]),
        memory_gib=int(match[2]) / _MIB_PER_GIB,
        network_gbps=None,
        ebs_mbps=None,
    )


def custom_machine_spec(name: str) -> InstanceSpec | None:
    """Read the size from a custom machine type name such as ``n2-custom-4-8192``.

    Args:
        name: The machine type.

    Returns:
        The vCPUs and memory the name states, or ``None`` when it is not a custom type's name.
    """
    shared = _CUSTOM_SHARED.fullmatch(name)
    match = shared or _CUSTOM_MACHINE.fullmatch(name)
    if match is None:
        return None
    return InstanceSpec(
        vcpu=_SHARED_CORE_VCPUS if shared else int(match[1]),
        memory_gib=int(match[1] if shared else match[2]) / _MIB_PER_GIB,
        network_gbps=None,
        ebs_mbps=None,
    )


def published_spec(provider: str, name: str) -> InstanceSpec | None:
    """Return the published size of machine type ``name``, or ``None`` when not listed.

    GCP names not in the size file are also read as Cloud SQL custom tiers and as custom machine
    types.
    """
    # Cloud SQL sells the N1 sizes under their own name with db- in front.
    known = name.removeprefix("db-") if provider == "gcp" and name.startswith("db-n1-") else name
    found = load_published_specs(provider).get(_key(provider, known))
    if found is None and provider == "gcp":
        return cloud_sql_custom_spec(name) or custom_machine_spec(name)
    return found
