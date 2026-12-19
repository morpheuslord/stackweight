"""Syntax tree nodes for parsed expressions."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import override


@dataclass(frozen=True, slots=True, kw_only=True)
class Node:
    """A syntax tree node with its source span and the depth of the tree below it."""

    start: int
    end: int
    depth: int = field(default=1, compare=False)

    def children(self) -> tuple[Node, ...]:
        """Return the direct child nodes in source order."""
        return ()


@dataclass(frozen=True, slots=True, kw_only=True)
class Literal(Node):
    """A literal value; ``kind`` is int, uint, double, string, bool or null."""

    kind: str


@dataclass(frozen=True, slots=True, kw_only=True)
class Ident(Node):
    """A variable name; ``absolute`` when written with a leading dot."""

    name: str
    absolute: bool = False


@dataclass(frozen=True, slots=True, kw_only=True)
class Select(Node):
    """Field selection ``operand.field``."""

    operand: Node
    field: str

    @override
    def children(self) -> tuple[Node, ...]:
        return (self.operand,)


@dataclass(frozen=True, slots=True, kw_only=True)
class Index(Node):
    """Indexing ``operand[index]``."""

    operand: Node
    index: Node

    @override
    def children(self) -> tuple[Node, ...]:
        return (self.operand, self.index)


@dataclass(frozen=True, slots=True, kw_only=True)
class Call(Node):
    """A function call, global (``target`` is None) or on a receiver."""

    function: str
    target: Node | None
    args: tuple[Node, ...]

    @override
    def children(self) -> tuple[Node, ...]:
        return self.args if self.target is None else (self.target, *self.args)


@dataclass(frozen=True, slots=True, kw_only=True)
class ListExpr(Node):
    """A list literal."""

    items: tuple[Node, ...]

    @override
    def children(self) -> tuple[Node, ...]:
        return self.items


@dataclass(frozen=True, slots=True, kw_only=True)
class MapExpr(Node):
    """A map literal."""

    entries: tuple[tuple[Node, Node], ...]

    @override
    def children(self) -> tuple[Node, ...]:
        return tuple(node for entry in self.entries for node in entry)


@dataclass(frozen=True, slots=True, kw_only=True)
class Unary(Node):
    """A unary operator, ``!`` or ``-``."""

    op: str
    operand: Node

    @override
    def children(self) -> tuple[Node, ...]:
        return (self.operand,)


@dataclass(frozen=True, slots=True, kw_only=True)
class Binary(Node):
    """A binary operator, including ``&&``, ``||`` and ``in``."""

    op: str
    left: Node
    right: Node

    @override
    def children(self) -> tuple[Node, ...]:
        return (self.left, self.right)


@dataclass(frozen=True, slots=True, kw_only=True)
class Conditional(Node):
    """The ternary ``cond ? then : otherwise``."""

    cond: Node
    then: Node
    otherwise: Node

    @override
    def children(self) -> tuple[Node, ...]:
        return (self.cond, self.then, self.otherwise)


@dataclass(frozen=True, slots=True, kw_only=True)
class Has(Node):
    """The ``has(operand.field)`` presence test."""

    arg: Select

    @override
    def children(self) -> tuple[Node, ...]:
        return (self.arg,)


@dataclass(frozen=True, slots=True, kw_only=True)
class Comprehension(Node):
    """A macro that iterates: ``all``, ``exists``, ``exists_one``, ``filter`` or ``map``.

    ``args`` holds the predicate, or for ``map`` the transform with an optional filter first.
    """

    macro: str
    range: Node
    var: str
    args: tuple[Node, ...]

    @override
    def children(self) -> tuple[Node, ...]:
        return (self.range, *self.args)
