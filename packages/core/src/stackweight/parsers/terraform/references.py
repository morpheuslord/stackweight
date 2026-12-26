"""Find the named values an expression reads (``var.x``, ``aws_subnet.a``, ``module.m``).

The evaluation order of a module and the reference edges between resources both come from
this walk over the syntax tree.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from stackweight.parsers.terraform.grammar import ExpressionSyntaxError, parse_expression
from stackweight.parsers.terraform.hclvalues import HclValue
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
_CONTEXT_ROOTS = frozenset({"count", "path", "terraform", "self"})
_NAMESPACES = frozenset({"var", "local", "module"})

type Pruner = Callable[[Node], HclValue]


@dataclass(frozen=True, slots=True)
class Reference:
    """One reference found in an expression.

    Attributes:
        key: ``var.x``, ``local.y``, ``module.m``, ``data.type.name``, ``type.name``, or
            ``each.value`` (resolved by the caller to the current ``for_each`` entry).
        index: the index expression right after a resource, data or module name, as in
            ``aws_subnet.private[count.index]``, used to pick the referenced instance.
        splat: whether the reference is followed by a splat (``aws_instance.api[*]``).
        output: for ``module.m.out`` or ``module.m[0].out``, the output name.
    """

    key: str
    index: Node | None = None
    splat: bool = False
    output: str | None = None


def find_references(expr: object, prune: Pruner | None = None) -> list[Reference]:
    """Return every reference in ``expr``, in source order, without duplicates removed.

    ``expr`` is HCL expression source or a normalised body (dicts and lists of sources).
    Invalid source yields no references. With ``prune``, a conditional whose condition
    ``prune`` evaluates to a known bool contributes only the branch it takes.
    """
    out: list[Reference] = []
    _walk_value(expr, out, prune)
    return out


def reference_keys(expr: object) -> set[str]:
    """Return the distinct reference keys in ``expr``."""
    return {ref.key for ref in find_references(expr)}


def _walk_value(expr: object, out: list[Reference], prune: Pruner | None = None) -> None:
    if isinstance(expr, str):
        try:
            node = parse_expression(expr)
        except ExpressionSyntaxError:
            return
        _walk(node, frozenset(), out, None, prune)
    elif isinstance(expr, list):
        for item in expr:
            _walk_value(item, out, prune)
    elif isinstance(expr, Preevaluated):
        _walk_value(expr.source, out, prune)
    elif isinstance(expr, dict) and expr.get(LABELS_KEY) and "content" in expr:
        _walk_dynamic(expr, out, prune)
    elif isinstance(expr, dict):
        for key, value in expr.items():
            if key in (BLOCK_MARKER, LABELS_KEY):
                continue
            if key.startswith("${") and key.endswith("}"):
                _walk_value(key[2:-1], out, prune)
            _walk_value(value, out, prune)


def _walk_dynamic(spec: dict[str, object], out: list[Reference], prune: Pruner | None) -> None:
    """Walk a ``dynamic`` block, leaving out references to its own iterator."""
    labels = spec.get(LABELS_KEY)
    label = labels[0] if isinstance(labels, list) and labels else ""
    iterator = spec.get("iterator")
    name = iterator if isinstance(iterator, str) else label
    _walk_value(spec.get("for_each"), out, prune)
    inner: list[Reference] = []
    for key, value in spec.items():
        if key not in ("for_each", "iterator", BLOCK_MARKER, LABELS_KEY):
            _walk_value(value, inner, prune)
    out.extend(r for r in inner if not r.key.startswith(f"{name}."))


def _walk(
    node: Node,
    bound: frozenset[str],
    out: list[Reference],
    parent: Node | None,
    prune: Pruner | None,
) -> None:
    if prune is not None and not bound and isinstance(node, Conditional):
        flag = prune(node.cond)
        if isinstance(flag, bool):
            _walk(node.cond, bound, out, node, prune)
            _walk(node.then if flag else node.other, bound, out, node, prune)
            return
    match node:
        case GetAttr(obj=GetAttr(obj=Name(name="resource"), name=type_), name=name) if (
            "resource" not in bound
        ):
            out.append(_with_index(f"{type_}.{name}", parent, node))
            return
        case GetAttr(obj=Name(name=root), name=attr) if root not in bound:
            ref = _root_reference(root, attr, node, parent)
            if ref is not None:
                out.append(ref)
        case GetAttr(
            obj=Index(obj=GetAttr(obj=Name(name="module"), name=called), key=key), name=output
        ) if "module" not in bound:
            out.append(Reference(f"module.{called}", index=key, output=output))
            _walk(key, bound, out, node, prune)
            return
        case Splat(
            source=GetAttr(obj=Name(name="module"), name=called), body=GetAttr() as body
        ) if "module" not in bound:
            out.append(Reference(f"module.{called}", splat=True, output=_first_name(body)))
            _walk(body, bound, out, node, prune)
            return
        case GetAttr(obj=GetAttr(obj=Name(name="data"), name=type_), name=name) if (
            "data" not in bound
        ):
            out.append(_with_index(f"data.{type_}.{name}", parent, node))
            return
        case _:
            pass
    for child, extra in _children(node):
        _walk(child, bound | extra, out, node, prune)


def _first_name(body: Node) -> str | None:
    """Return the name a splat reads from each element first, ``out`` in ``[*].out.id``."""
    while isinstance(body, GetAttr | Index):
        if isinstance(body, GetAttr) and isinstance(body.obj, SplatItem):
            return body.name
        body = body.obj
    return None


def _root_reference(root: str, attr: str, node: Node, parent: Node | None) -> Reference | None:
    if root == "module":
        output = parent.name if isinstance(parent, GetAttr) and parent.obj is node else None
        return Reference(f"module.{attr}", output=output)
    if root == "each":
        return Reference("each.value") if attr == "value" else None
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
