"""The parser output shared by the server, the agent and the engines."""

from __future__ import annotations

import json
from datetime import datetime
from typing import Final, Literal

from pydantic import BaseModel, ConfigDict, Field

from stackweight.models.graph import Edge
from stackweight.models.resource import Resource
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
