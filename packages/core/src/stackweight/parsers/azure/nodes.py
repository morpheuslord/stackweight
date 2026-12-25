"""The expression syntax tree shared by ARM template expressions and Bicep."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

__all__ = [
    "Array",
    "Binary",
    "Call",
    "Conditional",
    "CopyLoop",
    "Failure",
    "For",
    "Index",
    "Interpolated",
    "Lambda",
    "Literal",
    "Local",
    "Member",
    "Name",
    "Nested",
    "Node",
    "Object",
    "Property",
    "Spread",
    "Unary",
]


@dataclass(frozen=True, slots=True)
class Literal:
    """A value written in the source, objects and arrays without expressions included."""

    value: object


@dataclass(frozen=True, slots=True)
class Failure:
    """An expression that could not be read, with the reason."""

    reason: str


@dataclass(frozen=True, slots=True)
class Interpolated:
    """A string with expressions inside: ``'vm-${name}'``."""

    parts: tuple[str | Node, ...]


@dataclass(frozen=True, slots=True)
class Name:
    """A Bicep identifier: a parameter, variable, resource, module, import or local."""

    name: str


@dataclass(frozen=True, slots=True)
class Local:
    """A lambda variable, as ARM writes it (``lambdaVariables('x')``)."""

    name: str


@dataclass(frozen=True, slots=True)
class Call:
    """A function call, on a namespace, resource or import when ``target`` is set."""

    name: str
    args: tuple[Node, ...]
    target: Node | None = None


@dataclass(frozen=True, slots=True)
class Member:
    """``target.name``, or ``target.?name`` when ``safe``."""

    target: Node
    name: str
    safe: bool = False


@dataclass(frozen=True, slots=True)
class Nested:
    """``parent::child``, a resource declared inside another."""

    target: Node
    name: str


@dataclass(frozen=True, slots=True)
class Index:
    """``target[key]``; ``[?key]`` when ``safe`` and ``[^key]`` when ``from_end``."""

    target: Node
    key: Node
    safe: bool = False
    from_end: bool = False


@dataclass(frozen=True, slots=True)
class Unary:
    """``!x`` or ``-x``."""

    op: str
    operand: Node


@dataclass(frozen=True, slots=True)
class Binary:
    """A binary operation."""

    op: str
    left: Node
    right: Node


@dataclass(frozen=True, slots=True)
class Conditional:
    """``condition ? then : other``."""

    condition: Node
    then: Node
    other: Node


@dataclass(frozen=True, slots=True)
class Lambda:
    """``(a, b) => body``."""

    params: tuple[str, ...]
    body: Node


@dataclass(frozen=True, slots=True)
class Spread:
    """``...value`` inside an object or array."""

    value: Node


@dataclass(frozen=True, slots=True)
class Property:
    """One property of an object. The key is text, or an expression."""

    key: str | Node
    value: Node


@dataclass(frozen=True, slots=True)
class Object:
    """An object with at least one expression in it."""

    items: tuple[Property | Spread, ...]


@dataclass(frozen=True, slots=True)
class Array:
    """An array with at least one expression in it."""

    items: tuple[Node | Spread, ...]


@dataclass(frozen=True, slots=True)
class For:
    """``[for (item, index) in source: body]``, with ``if (condition)`` on the body."""

    item: str
    index: str | None
    source: Node
    body: Node
    condition: Node | None = None


@dataclass(frozen=True, slots=True)
class CopyLoop:
    """ARM's ``copy`` on a property, variable or output: ``input`` repeated ``count`` times."""

    name: str
    count: Node
    body: Node


type Node = (
    Literal
    | Failure
    | Interpolated
    | Name
    | Local
    | Call
    | Member
    | Nested
    | Index
    | Unary
    | Binary
    | Conditional
    | Lambda
    | Object
    | Array
    | For
    | CopyLoop
)


def object_items(node: Node) -> Mapping[str, Node] | None:
    """Return the properties of an object with plain keys, or ``None`` for anything else.

    A later property with the same name wins. Objects with a spread or an expression as a
    key have no fixed set of properties.
    """
    if isinstance(node, Literal) and isinstance(node.value, Mapping):
        return {str(k): Literal(v) for k, v in node.value.items()}
    if not isinstance(node, Object):
        return None
    out: dict[str, Node] = {}
    for item in node.items:
        if isinstance(item, Spread) or not isinstance(item.key, str):
            return None
        out[item.key] = item.value
    return out
