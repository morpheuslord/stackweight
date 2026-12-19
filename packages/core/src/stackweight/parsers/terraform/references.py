"""Find the named values an expression reads (``var.x``, ``aws_subnet.a``, ``module.m``).

The evaluation order of a module and the reference edges between resources both come from
this walk over the syntax tree.
"""

from __future__ import annotations

from dataclasses import dataclass

from stackweight.parsers.terraform.grammar import ExpressionSyntaxError, parse_expression
from stackweight.parsers.terraform.loader import BLOCK_MARKER, LABELS_KEY
from stackweight.parsers.terraform.scope import Preevaluated
from stackweight.parsers.terraform.syntax import (
    Binary,
    Call,
    Conditional,
    ForExpr,
    GetAttr,
    Index,
    Literal,
    Name,
    Node,
    ObjectCons,
    Splat,
    SplatItem,
    Template,
    TemplateIf,
    TupleCons,
    Unary,
)

# Root names that never refer to another object in the module.
_CONTEXT_ROOTS = frozenset({"count", "each", "path", "terraform", "self"})
_NAMESPACES = frozenset({"var", "local", "module"})


@dataclass(frozen=True, slots=True)
class Reference:
    """One reference found in an expression.

    Attributes:
        key: ``var.x``, ``local.y``, ``module.m``, ``data.type.name`` or ``type.name``.
        index: the index expression right after a resource or data name, as in
            ``aws_subnet.private[count.index]``, used to pick the referenced instance.
        splat: whether the reference is followed by a splat (``aws_instance.api[*]``).
    """

    key: str
    index: Node | None = None
    splat: bool = False


def find_references(expr: object) -> list[Reference]:
    """Return every reference in ``expr``, in source order, without duplicates removed.

    ``expr`` is HCL expression source or a normalised body (dicts and lists of sources).
    Invalid source yields no references.
    """
    out: list[Reference] = []
    _walk_value(expr, out)
    return out


def reference_keys(expr: object) -> set[str]:
    """Return the distinct reference keys in ``expr``."""
    return {ref.key for ref in find_references(expr)}


def _walk_value(expr: object, out: list[Reference]) -> None:
    if isinstance(expr, str):
        try:
            node = parse_expression(expr)
        except ExpressionSyntaxError:
            return
        _walk(node, frozenset(), out, parent=None)
    elif isinstance(expr, list):
        for item in expr:
            _walk_value(item, out)
    elif isinstance(expr, Preevaluated):
        _walk_value(expr.source, out)
    elif isinstance(expr, dict) and expr.get(LABELS_KEY) and "content" in expr:
        _walk_dynamic(expr, out)
    elif isinstance(expr, dict):
        for key, value in expr.items():
            if key in (BLOCK_MARKER, LABELS_KEY):
                continue
            if key.startswith("${") and key.endswith("}"):
                _walk_value(key[2:-1], out)
            _walk_value(value, out)


def _walk_dynamic(spec: dict[str, object], out: list[Reference]) -> None:
    """Walk a ``dynamic`` block, leaving out references to its own iterator."""
    labels = spec.get(LABELS_KEY)
    label = labels[0] if isinstance(labels, list) and labels else ""
    iterator = spec.get("iterator")
    name = iterator if isinstance(iterator, str) else label
    _walk_value(spec.get("for_each"), out)
    inner: list[Reference] = []
    for key, value in spec.items():
        if key not in ("for_each", "iterator", BLOCK_MARKER, LABELS_KEY):
            _walk_value(value, inner)
    out.extend(r for r in inner if not r.key.startswith(f"{name}."))


def _walk(node: Node, bound: frozenset[str], out: list[Reference], parent: Node | None) -> None:
    match node:
        case GetAttr(obj=Name(name=root), name=attr) if root not in bound:
            ref = _root_reference(root, attr, node, parent)
            if ref is not None:
                out.append(ref)
        case GetAttr(obj=GetAttr(obj=Name(name="data"), name=type_), name=name) if (
            "data" not in bound
        ):
            out.append(_with_index(f"data.{type_}.{name}", parent, node))
            return
        case _:
            pass
    for child, extra in _children(node):
        _walk(child, bound | extra, out, parent=node)


def _root_reference(root: str, attr: str, node: Node, parent: Node | None) -> Reference | None:
    if root in _NAMESPACES:
        return Reference(f"{root}.{attr}")
    if root in _CONTEXT_ROOTS or root == "data":
        return None
    return _with_index(f"{root}.{attr}", parent, node)


def _with_index(key: str, parent: Node | None, node: Node) -> Reference:
    if isinstance(parent, Index) and parent.obj is node:
        return Reference(key, index=parent.key)
    if isinstance(parent, Splat) and parent.source is node:
        return Reference(key, splat=True)
    return Reference(key)


def _children(node: Node) -> list[tuple[Node, frozenset[str]]]:
    none: frozenset[str] = frozenset()
    match node:
        case Literal() | Name() | SplatItem():
            return []
        case GetAttr(obj=obj):
            return [(obj, none)]
        case Index(obj=obj, key=key):
            return [(obj, none), (key, none)]
        case Splat(source=source, body=body):
            return [(source, none), (body, none)]
        case Call(args=args):
            return [(a, none) for a in args]
        case Unary(operand=operand):
            return [(operand, none)]
        case Binary(left=left, right=right):
            return [(left, none), (right, none)]
        case Conditional(cond=c, then=t, other=o):
            return [(c, none), (t, none), (o, none)]
        case TupleCons(items=items):
            return [(i, none) for i in items]
        case ObjectCons(items=items):
            return [(n, none) for pair in items for n in pair]
        case ForExpr():
            names = frozenset(n for n in (node.key_var, node.value_var) if n)
            inner = [node.value, *(n for n in (node.key, node.cond) if n is not None)]
            return [(node.collection, none), *((n, names) for n in inner)]
        case Template(parts=parts):
            return [(p, none) for p in parts if not isinstance(p, str)]
        case TemplateIf(cond=c, then=t, other=o):
            return [(c, none), (t, none), (o, none)]
        case _:
            names = frozenset(n for n in (node.key_var, node.value_var) if n)
            return [(node.collection, none), (node.body, names)]
