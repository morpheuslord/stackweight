"""Static analysis of a parsed expression: functions, references, numeric promotion and cost.

These checks run on the wrapper's own syntax tree (see ``syntax.py``) because the evaluator
library does not expose its tree to Python.
"""

from __future__ import annotations

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Final

from stackweight.expr.errors import ExpressionError
from stackweight.expr.nodes import (
    Binary,
    Call,
    Comprehension,
    Conditional,
    Has,
    Ident,
    Index,
    ListExpr,
    Literal,
    MapExpr,
    Node,
    Select,
    Unary,
)

# Functions an expression may call, with the accepted argument counts. Only the pure parts of
# the CEL standard library that return JSON values are allowed; CEL has no I/O functions, and
# nothing here reads files, the network, the clock or the environment. ``replace``,
# ``part``, ``capture`` and ``total`` are Stackweight's own (see :mod:`stackweight.expr.backend`).
_GLOBAL_FUNCTIONS: Final[dict[str, int]] = {
    "size": 1,
    "int": 1,
    "uint": 1,
    "double": 1,
    "string": 1,
    "bool": 1,
    "dyn": 1,
    "matches": 2,
}
_METHODS: Final[dict[str, int]] = {
    "size": 0,
    "contains": 1,
    "startsWith": 1,
    "endsWith": 1,
    "matches": 1,
    "replace": 2,
    "part": 2,
    "capture": 1,
    "total": 0,
}

# Static types used for numeric promotion. DYN marks a value read from the activation, whose
# numbers always reach the evaluator as doubles.
INT, UINT, DOUBLE, STRING, BOOL, NULL, LIST, MAP, DYN = (
    "int",
    "uint",
    "double",
    "string",
    "bool",
    "null",
    "list",
    "map",
    "dyn",
)
_LITERAL_TYPES: Final = {
    "int": INT,
    "uint": UINT,
    "double": DOUBLE,
    "string": STRING,
    "bool": BOOL,
    "null": NULL,
}
_CALL_TYPES: Final = {
    "size": INT,
    "int": INT,
    "uint": UINT,
    "double": DOUBLE,
    "string": STRING,
    "bool": BOOL,
    "contains": BOOL,
    "startsWith": BOOL,
    "endsWith": BOOL,
    "matches": BOOL,
    "replace": STRING,
    "part": STRING,
    "capture": STRING,
    "total": DOUBLE,
}
_PROMOTING_OPS: Final = frozenset({"+", "-", "*", "/", "<", "<=", ">", ">=", "==", "!=", "in"})
_NUMERIC_RESULT_OPS: Final = frozenset({"+", "-", "*", "/"})
_ACCUMULATING_MACROS: Final = frozenset({"map", "filter"})


def walk(node: Node) -> Iterator[Node]:
    """Yield ``node`` and every node below it."""
    yield node
    for child in node.children():
        yield from walk(child)


def check_functions(source: str, root: Node) -> None:
    """Reject calls outside the allowed function set or with the wrong number of arguments.

    Raises:
        ExpressionError: Naming the first function that is not allowed.
    """
    for node in walk(root):
        if not isinstance(node, Call):
            continue
        table = _GLOBAL_FUNCTIONS if node.target is None else _METHODS
        arity = table.get(node.function)
        if arity is None:
            raise ExpressionError(source, f"unknown function {node.function!r}")
        if len(node.args) != arity:
            raise ExpressionError(
                source, f"{node.function}() takes {arity} argument(s), got {len(node.args)}"
            )


def path_of(node: Node, bound: frozenset[str]) -> str | None:
    """Return the dotted path ``node`` reads from the activation, or None if it is not a path."""
    if isinstance(node, Ident):
        return None if (node.name in bound and not node.absolute) else node.name
    if isinstance(node, Select):
        parent = path_of(node.operand, bound)
        return None if parent is None else f"{parent}.{node.field}"
    return None


def references(root: Node) -> frozenset[str]:
    """Return the dotted field paths ``root`` reads from the activation.

    Paths stop at an index: ``attrs.tags["env"]`` reads ``attrs.tags``. Variables bound by a
    macro are not activation reads.
    """
    found: set[str] = set()

    def visit(node: Node, bound: frozenset[str]) -> None:
        path = path_of(node.arg if isinstance(node, Has) else node, bound)
        if path is not None:
            found.add(path)
            return
        if isinstance(node, Comprehension):
            visit(node.range, bound)
            for arg in node.args:
                visit(arg, bound | {node.var})
            return
        for child in node.children():
            visit(child, bound)

    visit(root, frozenset())
    return frozenset(found)


def presence_only(root: Node) -> frozenset[str]:
    """Return the paths ``root`` only asks for with ``has()``, never reading their value."""
    asked: set[str] = set()
    read: set[str] = set()

    def visit(node: Node, bound: frozenset[str]) -> None:
        path = path_of(node.arg if isinstance(node, Has) else node, bound)
        if path is not None:
            (asked if isinstance(node, Has) else read).add(path)
            return
        inner = bound | {node.var} if isinstance(node, Comprehension) else bound
        for child in node.children():
            visit(child, inner)

    visit(root, frozenset())
    return frozenset(
        a for a in asked if not any(r == a or r.startswith(f"{a}.") for r in read | asked - {a})
    )


def presence_only_fields(root: Node) -> frozenset[str]:
    """Return the field names that ``root`` only ever asks for with ``has()``.

    Unlike :func:`presence_only` this covers the fields of list items, which have no path:
    ``items.exists(i, !has(i.address))`` gives ``address``.
    """
    asked: set[str] = set()
    read: set[str] = set()

    def visit(node: Node) -> None:
        if isinstance(node, Has) and isinstance(node.arg, Select):
            asked.add(node.arg.field)
            visit(node.arg.operand)
            return
        if isinstance(node, Select):
            read.add(node.field)
        elif isinstance(node, Ident):
            read.add(node.name)
        for child in node.children():
            visit(child)

    visit(root)
    return frozenset(asked - read)


def promote_numbers(source: str, root: Node) -> str:
    """Rewrite ``source`` so integers meeting doubles are converted with ``double()``.

    CEL has no implicit conversion between int and double. Activation numbers reach the
    evaluator as doubles (as CEL does for JSON values), so ``attrs.size_gb * 2`` would fail.
    Where an operand of known integer type meets a double or an activation value, the operand is
    wrapped in ``double()``. Integer-only expressions such as ``7 / 2`` keep integer semantics.

    Returns:
        The rewritten source, which equals ``source`` when nothing needed promotion.
    """
    wraps: dict[int, Node] = {}

    def widen(node: Node, own: str, other: str) -> str:
        if own == INT and other in (DOUBLE, DYN):
            wraps[id(node)] = node
            return DOUBLE
        return own

    def element_type(items: tuple[Node, ...], env: dict[str, str]) -> str:
        kinds = [infer(item, env) for item in items]
        if INT in kinds and (DOUBLE in kinds or DYN in kinds):
            kinds = [widen(item, kind, DOUBLE) for item, kind in zip(items, kinds, strict=True)]
        return kinds[0] if kinds and all(k == kinds[0] for k in kinds) else DYN

    def infer(node: Node, env: dict[str, str]) -> str:
        if isinstance(node, Literal):
            return _LITERAL_TYPES[node.kind]
        if isinstance(node, Ident):
            return DYN if node.absolute else env.get(node.name, DYN)
        if isinstance(node, Index) and isinstance(node.operand, ListExpr):
            infer(node.index, env)
            return element_type(node.operand.items, env)
        if isinstance(node, Unary):
            kind = infer(node.operand, env)
            return BOOL if node.op == "!" else kind
        if isinstance(node, Binary):
            return infer_binary(node, env)
        if isinstance(node, Conditional):
            infer(node.cond, env)
            then, otherwise = infer(node.then, env), infer(node.otherwise, env)
            then = widen(node.then, then, otherwise)
            otherwise = widen(node.otherwise, otherwise, then)
            return then if then == otherwise else DYN
        if isinstance(node, ListExpr):
            element_type(node.items, env)
            return LIST
        if isinstance(node, Comprehension):
            infer(node.range, env)
            items = node.range.items if isinstance(node.range, ListExpr) else None
            var_type = DYN if items is None else element_type(items, env)
            inner = {**env, node.var: var_type}
            for arg in node.args:
                infer(arg, inner)
            return LIST if node.macro in _ACCUMULATING_MACROS else BOOL
        for child in node.children():
            infer(child, env)
        if isinstance(node, Call):
            return _CALL_TYPES.get(node.function, DYN)
        if isinstance(node, Has):
            return BOOL
        return MAP if isinstance(node, MapExpr) else DYN

    def infer_binary(node: Binary, env: dict[str, str]) -> str:
        left, right = infer(node.left, env), infer(node.right, env)
        if node.op in _PROMOTING_OPS:
            left, right = widen(node.left, left, right), widen(node.right, right, left)
        if node.op not in _NUMERIC_RESULT_OPS and node.op != "%":
            return BOOL
        if left == right and left != DYN:
            return left
        return DOUBLE if DOUBLE in (left, right) and node.op != "%" else DYN

    infer(root, {})
    if not wraps:
        return source
    edits: list[tuple[int, int, str]] = []
    for node in wraps.values():
        width = node.end - node.start
        edits.append((node.start, -width, "double("))
        edits.append((node.end, width, ")"))
    out: list[str] = []
    last = 0
    for position, _, text in sorted(edits, key=lambda e: (e[0], e[2] == "double(", e[1])):
        out.append(source[last:position])
        out.append(text)
        last = position
    out.append(source[last:])
    return "".join(out)


@dataclass(frozen=True, slots=True)
class CostModel:
    """Estimates evaluation cost from the syntax tree and the sizes of the inputs.

    One unit is one step of the evaluator: reading a field, applying an operator or calling a
    function. A macro costs its range plus, per item, its body plus one. ``map`` and ``filter``
    also pay for building their result list, which both native evaluators measured in the
    ADR-0002 spike do in time proportional to the square of the list length.
    """

    root: Node

    @property
    def iterates(self) -> bool:
        """Whether the expression has a macro, so its cost depends on its inputs."""
        return any(isinstance(node, Comprehension) for node in walk(self.root))

    def estimate(self, size_of: Callable[[str], int | None], fallback: int) -> int:
        """Return the estimated cost.

        Args:
            size_of: Gives the length of the list, map or string at a path, or None when the
                path does not resolve.
            fallback: The size assumed for a range whose length cannot be read: the largest
                collection found in the inputs.
        """

        def bound(node: Node, bound_vars: frozenset[str]) -> int:
            path = path_of(node, bound_vars)
            if path is not None:
                return size_of(path) or 0
            if isinstance(node, ListExpr):
                return len(node.items)
            if isinstance(node, MapExpr):
                return len(node.entries)
            if isinstance(node, Comprehension) and node.macro in _ACCUMULATING_MACROS:
                return bound(node.range, bound_vars)
            if isinstance(node, Binary) and node.op == "+":
                return bound(node.left, bound_vars) + bound(node.right, bound_vars)
            if isinstance(node, Conditional):
                return max(bound(node.then, bound_vars), bound(node.otherwise, bound_vars))
            return fallback

        def cost(node: Node, bound_vars: frozenset[str]) -> int:
            if isinstance(node, Comprehension):
                items = bound(node.range, bound_vars)
                inner = bound_vars | {node.var}
                body = sum(cost(arg, inner) for arg in node.args)
                total = cost(node.range, bound_vars) + items * (body + 1)
                if node.macro in _ACCUMULATING_MACROS:
                    total += items * (items + 1) // 2
                return total
            return 1 + sum(cost(child, bound_vars) for child in node.children())

        return cost(self.root, frozenset())
