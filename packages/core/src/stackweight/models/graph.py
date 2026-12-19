"""Edges between resources in the canonical graph."""

from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class EdgeKind(StrEnum):
    """Why two resources are connected."""

    REFERENCE = "reference"
    NETWORK = "network"
    PLACEMENT = "placement"
    SECURITY_GROUP = "security_group"
    DATA_FLOW = "data_flow"
    DERIVED = "derived"


class Edge(BaseModel):
    """A directed edge between two resource addresses.

    In JSON the endpoints are named ``from`` and ``to``; in Python they are ``source`` and
    ``target`` because ``from`` is a keyword.
    """

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        validate_by_name=True,
        validate_by_alias=True,
        serialize_by_alias=True,
    )

    source: str = Field(alias="from")
    target: str = Field(alias="to")
    kind: EdgeKind
    attribute: str | None = None
