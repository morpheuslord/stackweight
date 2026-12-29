"""Tell which resources of the code a running resource can be.

The list is ``kinds.yaml``. :func:`kind_of` reads a resource's kind from what cloudg says about it.
"""

from __future__ import annotations

import functools
import re
from collections.abc import Mapping
from importlib.resources import files
from types import MappingProxyType
from typing import Any, Final

from pydantic import BaseModel, ConfigDict

from stackweight.yamlsafe import load_yaml

__all__ = ["TAGS", "Kind", "kind_of", "kinds", "kinds_of_type"]

TAGS: Final = "tags"
"""Stands for the Name tag among the attributes that name a resource."""

_KUBERNETES: Final = re.compile(r"^k8s://.+/(?P<space>[^/]+)/(?P<kind>[A-Z]\w+)/(?P<name>[^/]+)$")


class Kind(BaseModel):
    """One kind of running resource; ``kinds.yaml`` says what each field is."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    types: tuple[str, ...]
    step: str | None = None
    name: tuple[str, ...] = ("name",)
    same: dict[str, str] = {}
    whole_account: bool = False


@functools.cache
def kinds() -> Mapping[str, Kind]:
    """Return every kind by its key: ``aws/ec2:instance``, ``azure/microsoft.sql/servers``."""
    text = (files(__package__) / "kinds.yaml").read_text(encoding="utf-8")
    return MappingProxyType(
        {
            f"{provider}/{key}": Kind.model_validate(entry)
            for provider, entries in load_yaml(text).items()
            for key, entry in entries.items()
        }
    )


@functools.cache
def kinds_of_type() -> Mapping[str, tuple[str, ...]]:
    """Return the kinds that a canonical type of the code can run as."""
    out: dict[str, tuple[str, ...]] = {}
    for key, kind in kinds().items():
        for type_ in kind.types:
            out[type_] = (*out.get(type_, ()), key)
    return MappingProxyType(out)


def _aws(arn: str) -> str:
    parts = arn.split(":", 5)
    if len(parts) < 6:  # an ARN has six parts
        return "aws/other"
    service, rest = parts[2], parts[5]
    plain = f"aws/{service}:"
    if plain in kinds():
        # A subscription of a topic and an object of a bucket have more after the name.
        return plain if not re.search(r"[:/]", rest) else "aws/other"
    return plain + (re.split(r"[:/]", rest.lstrip("/"), maxsplit=1)[0] if rest else "")


def kind_of(provider: str, identifier: str, metadata: Mapping[str, Any]) -> str:
    """Return the key of a running resource's kind; it need not be one that ``kinds.yaml`` has."""
    if identifier.startswith("k8s://"):
        found = _KUBERNETES.match(identifier)
        return f"kubernetes/{found['kind']}" if found else "kubernetes/other"
    if provider == "aws":
        return _aws(identifier) if identifier.startswith("arn:") else "aws/other"
    name = "resource_type" if provider == "azure" else "gcp_asset_type"
    native = metadata.get(name)
    if not isinstance(native, str) or not native:
        return f"{provider}/other"
    return f"{provider}/{native.lower() if provider == 'azure' else native}"
