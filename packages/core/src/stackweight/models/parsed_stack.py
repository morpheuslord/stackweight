"""The parser output shared by the server, the agent and the engines."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field

from stackweight.models.graph import Edge
from stackweight.models.resource import ProviderName, Resource
from stackweight.models.values import Origin

SCHEMA_VERSION: Final = "1.1"
"""The version this release writes. 1.1 added ``frameworks`` and the newer stack kinds."""

type SchemaVersion = Literal["1.0", "1.1"]
"""Every version this release reads."""

SCHEMA_VERSIONS: Final = ("1.0", "1.1")
"""The versions of :data:`SchemaVersion`."""

type Framework = Literal[
    "terraform", "ansible", "cloudformation", "cdk", "arm", "bicep", "kubernetes"
]
"""An infrastructure format the parsers read."""


class UnknownRecord(BaseModel):
    """A value the parser could not determine, listed so the user can see or fill it.

    ``attribute`` is ``"count"`` for an unknown instance count. ``variable`` is set when the
    attribute's expression was exactly ``var.<name>``; ``depends_on_vars`` lists every
    variable the expression read.
    """

    model_config = ConfigDict(extra="forbid")

    address: str | None
    attribute: str | None
    reason: str
    fillable: bool
    variable: str | None = None
    depends_on_vars: list[str] = Field(default_factory=list)


class InventoryStats(BaseModel):
    """File counts for the scanned stack."""

    model_config = ConfigDict(extra="forbid")

    files_total: int
    files_parsed: int
    files_skipped: int
    config_tasks: int = 0


class StackWarning(BaseModel):
    """A problem that did not stop the parse, such as a syntax error in one file."""

    model_config = ConfigDict(extra="forbid")

    code: str
    message: str
    origin: Origin | None = None


class Deployment(BaseModel):
    """One part of the system that is deployed by itself: a root of one framework.

    Attributes:
        name: Its name in the system, unique in the stack, such as ``base`` or ``photos``.
        root: The directory or file it is read from, relative to the stack.
        framework: What it is written in.
        providers: The clouds and platforms its resources are on, the largest first.
        platform: The service a Kubernetes deployment runs on (``eks``, ``aks``, ``gke`` or
            ``self_managed``), when it is known.
        role: ``live`` for a part of the live system, ``copy`` for a test or staging copy of it. A
            copy has a total and a load of its own and is never added to the live one.
        copy_of: The deployment a copy stands for, when it is one deployment and not the system.
        kept_from: The version this deployment was carried over from, because it could not be read
            this time.
    """

    model_config = ConfigDict(extra="forbid")

    name: str
    root: str
    framework: Framework
    providers: list[ProviderName] = Field(default_factory=list)
    platform: Literal["eks", "aks", "gke", "self_managed"] | None = None
    role: Literal["live", "copy"] = "live"
    copy_of: str | None = None
    kept_from: str | None = None


class Overlap(BaseModel):
    """The same real thing declared by two deployments. It is counted once, for its owner.

    Attributes:
        address: The resource that counts.
        others: The same thing, as other deployments declare it.
        reason: How it was recognised, such as "both are the bucket shop-media".
        decided: Whether a person chose the owner; otherwise the first deployment has it.
    """

    model_config = ConfigDict(extra="forbid")

    address: str
    others: list[str]
    reason: str
    decided: bool = False


class ParsedStack(BaseModel):
    """The canonical graph of one stack: resources, edges, unknowns and warnings.

    ``stack_kind`` is the framework, or ``mixed`` for more than one; ``frameworks`` names them
    all. A document of schema version 1.0 has no ``frameworks``.
    """

    model_config = ConfigDict(extra="forbid", serialize_by_alias=True)

    schema_version: SchemaVersion
    tool_version: str
    stack_kind: Framework | Literal["mixed"]
    frameworks: list[Framework] = Field(default_factory=list)
    deployments: list[Deployment] = Field(default_factory=list)
    overlaps: list[Overlap] = Field(default_factory=list)
    created_at: datetime
    resources: list[Resource]
    edges: list[Edge]
    unknowns: list[UnknownRecord]
    inventory: InventoryStats
    warnings: list[StackWarning]

    def resource(self, address: str) -> Resource:
        """Return the resource with ``address``.

        Raises:
            KeyError: when no resource has that address.
        """
        for item in self.resources:
            if item.address == address:
                return item
        raise KeyError(address)

    def to_canonical_json(self) -> bytes:
        """Serialise with sorted keys, no insignificant whitespace, UTF-8 encoded."""
        data = self.model_dump(mode="json", by_alias=True)
        return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode(
            "utf-8"
        )
