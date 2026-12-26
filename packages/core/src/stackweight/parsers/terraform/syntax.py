"""Syntax tree for HCL expressions, produced by the grammar and walked by the evaluator."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal as OneOf

type SplatTakes = OneOf["all", "names", "none"]


@dataclass(frozen=True, slots=True)
class Literal:
    """A number, bool, null or plain string."""

    value: bool | int | float | str | None


@dataclass(frozen=True, slots=True)
class Name:
    """A root identifier such as ``var``, ``aws_instance`` or a for-loop variable."""

    name: str


@dataclass(frozen=True, slots=True)
class GetAttr:
    """``obj.name``."""

    obj: Node
    name: str


@dataclass(frozen=True, slots=True)
class Index:
    """``obj[key]``."""

    obj: Node
    key: Node


@dataclass(frozen=True, slots=True)
class SplatItem:
    """The current element inside a splat body."""


@dataclass(frozen=True, slots=True)
class Splat:
    """``source[*]<body>``: ``body`` is applied to each element (``SplatItem``).

    Attributes:
        source: what is iterated.
        body: what is read from each element.
        takes: which steps written after it still belong to ``body``: all of them for ``[*]``,
            only ``.name`` for the older ``.*``, none for a splat in parentheses.
    """

    source: Node
    body: Node
    takes: SplatTakes = "all"


@dataclass(frozen=True, slots=True)
class Call:
    """A function call; ``expand`` is set when the last argument ends with ``...``."""

    name: str
    args: tuple[Node, ...]
    expand: bool = False


@dataclass(frozen=True, slots=True)
class Unary:
    """``!x`` or ``-x``."""

    op: str
    operand: Node


@dataclass(frozen=True, slots=True)
class Binary:
    """Arithmetic, comparison and logical operators."""

    op: str
    left: Node
    right: Node


@dataclass(frozen=True, slots=True)
class Conditional:
    """``cond ? then : other``."""

    cond: Node
    then: Node
    other: Node


@dataclass(frozen=True, slots=True)
class TupleCons:
    """``[a, b, c]``."""

    items: tuple[Node, ...]


@dataclass(frozen=True, slots=True)
class ObjectCons:
    """``{k = v, ...}``; keys written as bare names are ``Literal`` strings."""

    items: tuple[tuple[Node, Node], ...]


@dataclass(frozen=True, slots=True)
class ForExpr:
    """``[for k, v in coll : value if cond]`` or ``{for ... : key => value...}``."""

    key_var: str | None
    value_var: str
    collection: Node
    value: Node
    key: Node | None = None
    cond: Node | None = None
    group: bool = False


@dataclass(frozen=True, slots=True)
class TemplateIf:
    """``%{ if cond }...%{ else }...%{ endif }`` inside a template."""

    cond: Node
    then: Template
    other: Template


@dataclass(frozen=True, slots=True)
class TemplateFor:
    """``%{ for k, v in coll }...%{ endfor }`` inside a template."""

    key_var: str | None
    value_var: str
    collection: Node
    body: Template


@dataclass(frozen=True, slots=True)
class Template:
    """A quoted string: literal text, interpolations and directives."""

    parts: tuple[str | Node, ...]


type Node = (
    Literal
    | Name
    | GetAttr
    | Index
    | SplatItem
    | Splat
    | Call
    | Unary
    | Binary
    | Conditional
    | TupleCons
    | ObjectCons
    | ForExpr
    | Template
    | TemplateIf
    | TemplateFor
)
