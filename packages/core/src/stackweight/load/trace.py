"""Derivation traces: how every number in a load result was reached.

Each figure the load engine produces is added to a :class:`TraceStore` as a
:class:`TraceNode` naming its value, unit, the expression that produced it, the nodes it was
computed from, and, where it comes from outside the definitions, a reference such as a
benchmark entry id, a price SKU or a resource address. The UI renders the tree under a node
as the "why" panel.

Nodes can only point at nodes added before them, so a trace is always acyclic.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from stackweight.errors import StackweightError

__all__ = ["TraceNode", "TraceStore"]


class FigureTooLarge(StackweightError):
    """A result has more digits than a number holds, mostly from a figure with zeros too many."""


class TraceNode(BaseModel):
    """One step of a derivation.

    Attributes:
        id: The node's id within its store.
        label: What the value is, in plain words.
        value: The value, or None when it could not be computed.
        unit: The value's unit, such as ``events/s``.
        expression: The expression that produced the value, if any.
        children: Ids of the nodes the value was computed from.
        ref: A benchmark entry id, price SKU or resource address the value comes from.
    """

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    id: str
    label: str
    value: float | None
    unit: str
    expression: str | None = None
    children: list[str] = Field(default_factory=list)
    ref: str | None = None


class TraceStore:
    """Collects the trace nodes of one evaluation. Ids are ``n1``, ``n2``, ... in order."""

    __slots__ = ("_nodes",)

    def __init__(self) -> None:
        """Create an empty store."""
        self._nodes: dict[str, TraceNode] = {}

    def __len__(self) -> int:
        """Return the number of nodes."""
        return len(self._nodes)

    def add(
        self,
        label: str,
        value: float | None,
        unit: str,
        *,
        expression: str | None = None,
        children: Sequence[str] = (),
        ref: str | None = None,
    ) -> str:
        """Add a node and return its id.

        Args:
            label: What the value is.
            value: The value, or None when unknown; must be finite.
            unit: The value's unit.
            expression: The expression that produced it.
            children: Ids of existing nodes it was computed from.
            ref: An outside reference for the value.

        Returns:
            The new node's id.

        Raises:
            KeyError: When a child id is not in the store.
            FigureTooLarge: When ``value`` is not finite.
        """
        if value is not None and not math.isfinite(value):
            msg = f"{label} is too large to count with; check the figures of the load"
            raise FigureTooLarge(msg)
        for child in children:
            if child not in self._nodes:
                raise KeyError(child)
        node_id = f"n{len(self._nodes) + 1}"
        self._nodes[node_id] = TraceNode(
            id=node_id,
            label=label,
            value=value,
            unit=unit,
            expression=expression,
            children=list(children),
            ref=ref,
        )
        return node_id

    def get(self, node_id: str) -> TraceNode:
        """Return the node with ``node_id``.

        Raises:
            KeyError: When there is no such node.
        """
        return self._nodes[node_id]

    def tree(self, node_id: str, max_depth: int = 12) -> dict[str, Any]:
        """Return the derivation under ``node_id`` as nested dictionaries.

        Each level holds the node's fields with ``children`` replaced by the child trees.
        Below ``max_depth`` levels, ``children`` is empty and ``truncated`` is true.

        Args:
            node_id: The root node.
            max_depth: Most levels to include below the root.

        Returns:
            The nested tree.

        Raises:
            KeyError: When there is no such node.
        """
        node = self._nodes[node_id]
        out: dict[str, Any] = node.model_dump(exclude={"children"})
        if node.children and max_depth <= 0:
            out["children"] = []
            out["truncated"] = True
        else:
            out["children"] = [self.tree(child, max_depth - 1) for child in node.children]
        return out

    def to_json(self) -> dict[str, TraceNode]:
        """Return every node by id, in the order added."""
        return dict(self._nodes)
