"""Evaluate HCL expressions against a ``Scope``, propagating ``Unknown`` instead of failing.

Expression source is parsed by ``grammar.parse_expression``. Errors Terraform would report
(wrong types, missing keys, unsupported functions) become ``Unknown`` with the reason at the
top level; ``try`` and ``can`` see them as errors, as in Terraform. A conditional with a known
condition evaluates only the chosen branch, and ``false && x`` / ``true || x`` do not need
``x``.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from stackweight.models.values import Source, Unknown, first_unknown
from stackweight.parsers.terraform import operators
from stackweight.parsers.terraform.access import (
    get_attr,
    index_value,
    iteration_pairs,
    missing_reason,
)
from stackweight.parsers.terraform.fn_filesystem import FILE_FUNCTIONS, Sandbox
from stackweight.parsers.terraform.functions import FunctionRegistry
from stackweight.parsers.terraform.grammar import parse_expression
from stackweight.parsers.terraform.hclvalues import (
    Assumed,
    ComputedObject,
    EvalError,
    HclValue,
    find_unknown,
    to_bool,
    to_string,
    type_name,
)
from stackweight.parsers.terraform.loader import BLOCK_MARKER, LABELS_KEY
from stackweight.parsers.terraform.precise import checked_size
from stackweight.parsers.terraform.references import reference_keys
from stackweight.parsers.terraform.scope import Preevaluated, Provenance, Scope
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
    TemplateFor,
    TemplateIf,
    TupleCons,
    Unary,
)
from stackweight.parsers.terraform.template_parser import TemplateParser
from stackweight.parsers.terraform.templates import render, single_interpolation
from stackweight.parsers.terraform.textscan import quote_template

_SPLAT = "\x00splat"
_FIXED_ROOTS = frozenset({"var", "local", "module", "data", "path", "terraform"})


@dataclass(frozen=True, slots=True)
class Evaluation:
    """An evaluated value with the provenance of everything it read."""

    value: HclValue
    provenance: Provenance

    @property
    def sources(self) -> frozenset[Source]:
        """Sources of the values the expression read."""
        return self.provenance.sources

    @property
    def variables(self) -> frozenset[str]:
        """Names of the input variables the expression read."""
        return self.provenance.variables

    @property
    def assumptions(self) -> frozenset[str]:
        """Reasons for every assumed value the expression used."""
        return self.provenance.assumptions


@dataclass(slots=True)
class _Context:
    provenance: Provenance = field(default_factory=Provenance)

    def add(self, other: Provenance | None) -> None:
        if other is not None:
            self.provenance = self.provenance.merge(other)

    def trace(self, target: HclValue, key: HclValue) -> None:
        """Add the provenance of a resource attribute being read."""
        if isinstance(target, ComputedObject) and isinstance(key, str):
            found = target.provenance.get(key)
            if isinstance(found, Provenance):
                self.add(found)

    def assume(self, value: HclValue) -> HclValue:
        if isinstance(value, Assumed):
            self.add(Provenance(assumptions=frozenset({value.reason})))
            return value.value
        return value


class TerraformEvaluator:
    """Evaluates Terraform expressions with a function registry."""

    def __init__(self, functions: FunctionRegistry) -> None:
        """Use ``functions`` for function calls."""
        self.functions = functions

    def evaluate(self, expr: object, scope: Scope) -> HclValue:
        """Evaluate expression source or a normalised body; failures become ``Unknown``."""
        return self.evaluate_detailed(expr, scope).value

    def evaluate_detailed(self, expr: object, scope: Scope) -> Evaluation:
        """Evaluate ``expr`` and report the provenance of everything it read."""
        ctx = _Context()
        try:
            value = self._value(expr, scope, ctx)
        except RecursionError:  # lists or objects in each other, as JSON allows them
            value = Unknown.of("expression nested too deeply")
        return Evaluation(value, ctx.provenance)

    def evaluate_node(self, node: Node, scope: Scope) -> HclValue:
        """Evaluate a parsed node; failures become ``Unknown``."""
        try:
            return self.eval_node(node, scope, _Context())
        except EvalError as exc:
            return Unknown.of(str(exc))

    def references(self, expr: object) -> set[str]:
        """Return the references in ``expr`` (``aws_subnet.a.id`` gives ``aws_subnet.a``)."""
        return reference_keys(expr)

    def _value(self, expr: object, scope: Scope, ctx: _Context) -> HclValue:
        if isinstance(expr, Preevaluated):
            ctx.add(expr.provenance)
            return expr.value
        if isinstance(expr, str):
            try:
                return self.eval_node(parse_expression(expr), scope, ctx)
            except EvalError as exc:
                return Unknown.of(str(exc))
            except RecursionError:
                return Unknown.of("expression nested too deeply")
        if isinstance(expr, list):
            return [self._value(item, scope, ctx) for item in expr]
        if isinstance(expr, dict):
            return self._value_dict(expr, scope, ctx)
        if expr is None or isinstance(expr, bool | int | float):
            return expr
        return Unknown.of(f"unsupported value of type {type(expr).__name__}")

    def _value_dict(self, expr: dict[object, object], scope: Scope, ctx: _Context) -> HclValue:
        out: dict[str, HclValue] = {}
        for key, value in expr.items():
            if key in (BLOCK_MARKER, LABELS_KEY) or not isinstance(key, str):
                continue
            name: HclValue = key
            if key.startswith("${") and key.endswith("}"):
                name = self._value(key[2:-1], scope, ctx)
            if isinstance(name, Unknown):
                return name
            try:
                out[to_string(name)] = self._value(value, scope, ctx)
            except EvalError as exc:
                return Unknown.of(str(exc))
        return out

    def eval_node(self, node: Node, scope: Scope, ctx: _Context) -> HclValue:
        """Evaluate one syntax node.

        Raises:
            EvalError: for errors Terraform reports; callers turn them into ``Unknown``.
        """
        match node:
            case Literal(value=value):
                return value
            case Name(name=name):
                return self._name(name, scope)
            case GetAttr(obj=GetAttr(obj=Name(name="resource"), name=type_), name=attr) if (
                "resource" not in scope.names
            ):
                return self._root_attr(type_, attr, scope, ctx)
            case GetAttr(obj=Name(name=root), name=attr) if root not in scope.names:
                return ctx.assume(self._root_attr(root, attr, scope, ctx))
            case GetAttr(obj=obj, name=attr):
                target = self.eval_node(obj, scope, ctx)
                ctx.trace(target, attr)
                return ctx.assume(get_attr(target, attr))
            case Index(obj=obj, key=key):
                target = self.eval_node(obj, scope, ctx)
                index = self.eval_node(key, scope, ctx)
                ctx.trace(target, index)
                return ctx.assume(index_value(target, index))
            case SplatItem():
                return scope.names.get(_SPLAT)
            case Splat(source=source, body=body):
                return self._splat(self.eval_node(source, scope, ctx), body, scope, ctx)
            case Call():
                return ctx.assume(self._call(node, scope, ctx))
            case Unary(op=op, operand=operand):
                return operators.unary(op, self.eval_node(operand, scope, ctx))
            case Binary(op=op, left=left, right=right) if op in ("&&", "||"):
                return self._logical(op, left, right, scope, ctx)
            case Binary(op=op, left=left, right=right):
                lhs = self.eval_node(left, scope, ctx)
                return operators.binary(op, lhs, self.eval_node(right, scope, ctx))
            case Conditional(cond=cond, then=then, other=other):
                flag = self.eval_node(cond, scope, ctx)
                if isinstance(flag, Unknown):
                    return flag
                return self.eval_node(then if to_bool(flag) else other, scope, ctx)
            case TupleCons(items=items):
                return [self.eval_node(item, scope, ctx) for item in items]
            case ObjectCons(items=items):
                return self._object(items, scope, ctx)
            case ForExpr():
                return self._for(node, scope, ctx)
            case Template():
                single = single_interpolation(node)
                if single is not None:
                    return self.eval_node(single, scope, ctx)
                return render(node, lambda n, s: self.eval_node(n, s, ctx), scope)
            case TemplateIf() | TemplateFor():
                return render(Template((node,)), lambda n, s: self.eval_node(n, s, ctx), scope)
        raise EvalError(
            f"unsupported expression: {type(node).__name__}"
        )  # pragma: no cover  # every node type is matched

    def _name(self, name: str, scope: Scope) -> HclValue:
        if name in scope.names:
            return scope.names[name]
        if name == "self":
            return scope.self_value
        if name in ("count", "each"):
            bound = scope.count if name == "count" else scope.each
            if bound is None:
                raise EvalError(f"{name} is not available here")
            return dict(bound)
        if name in _FIXED_ROOTS:
            raise EvalError(f"{name} must be followed by an attribute name")
        return dict(scope.resources.get(name, {}))

    def _root_attr(self, root: str, attr: str, scope: Scope, ctx: _Context) -> HclValue:
        if root in ("var", "local", "module"):
            table = {"var": scope.var, "local": scope.local, "module": scope.module}[root]
            ctx.add(scope.provenance.get(f"{root}.{attr}"))
            if attr in table:
                return table[attr]
            return Unknown.of(missing_reason(root, attr))
        if root == "data":
            return ComputedObject(
                scope.data.get(attr, {}),
                f"data.{attr}",
                missing_reason=f"reference to undeclared data source: data.{attr}.{{name}}",
            )
        if root in ("path", "terraform"):
            return get_attr(dict(scope.path if root == "path" else scope.terraform), attr)
        if root in ("count", "each"):
            ctx.add(scope.provenance.get("count" if root == "count" else "for_each"))
            return get_attr(self._name(root, scope), attr)
        if root == "self":
            return get_attr(scope.self_value, attr)
        instances = scope.resources.get(root, {})
        ctx.add(scope.provenance.get(f"{root}.{attr}"))
        if attr in instances:
            return instances[attr]
        return Unknown.of(f"reference to undeclared resource: {root}.{attr}")

    def _splat(self, source: HclValue, body: Node, scope: Scope, ctx: _Context) -> HclValue:
        if isinstance(source, Unknown):
            return source
        if source is None:
            return []
        items = source if isinstance(source, list) else [source]
        return [self.eval_node(body, scope.with_names({_SPLAT: item}), ctx) for item in items]

    def _logical(self, op: str, left: Node, right: Node, scope: Scope, ctx: _Context) -> HclValue:
        lhs = self.eval_node(left, scope, ctx)
        shortcut = operators.logical_known(op, lhs)
        if shortcut is not None:
            return shortcut
        return operators.logical(op, lhs, self.eval_node(right, scope, ctx))

    def _object(
        self, items: tuple[tuple[Node, Node], ...], scope: Scope, ctx: _Context
    ) -> HclValue:
        out: dict[str, HclValue] = {}
        for key_node, value_node in items:
            key = self.eval_node(key_node, scope, ctx)
            if isinstance(key, Unknown):
                return key
            out[to_string(key)] = self.eval_node(value_node, scope, ctx)
        return out

    def _for(self, node: ForExpr, scope: Scope, ctx: _Context) -> HclValue:
        pairs = iteration_pairs(self.eval_node(node.collection, scope, ctx))
        if isinstance(pairs, Unknown):
            return pairs
        values: list[HclValue] = []
        groups: dict[str, list[HclValue]] = {}
        mapping: dict[str, HclValue] = {}
        for key, item in pairs:
            names: dict[str, HclValue] = {node.value_var: item}
            if node.key_var:
                names[node.key_var] = key
            inner = scope.with_names(names)
            if node.cond is not None:
                keep = self.eval_node(node.cond, inner, ctx)
                if isinstance(keep, Unknown):
                    return keep
                if not to_bool(keep):
                    continue
            value = self.eval_node(node.value, inner, ctx)
            if node.key is None:
                values.append(value)
                continue
            name = self.eval_node(node.key, inner, ctx)
            if isinstance(name, Unknown):
                return name
            text = to_string(name)
            if node.group:
                groups.setdefault(text, []).append(value)
            elif text in mapping:
                raise EvalError(f"duplicate key in for expression: {text}")
            else:
                mapping[text] = value
        if node.key is None:
            return values
        return dict(groups) if node.group else mapping

    def _call(self, node: Call, scope: Scope, ctx: _Context) -> HclValue:
        if node.name in ("try", "can"):
            return self._special(node, scope, ctx)
        args = [self.eval_node(a, scope, ctx) for a in node.args]
        if node.expand:
            last = args.pop() if args else None
            if isinstance(last, Unknown):
                return last
            if not isinstance(last, list):
                raise EvalError(f"{node.name}: expansion needs a list, got {type_name(last)}")
            args.extend(last)
        sandbox = self.functions.sandbox
        if node.name in FILE_FUNCTIONS and sandbox is not None:
            return self._file_call(sandbox, node.name, args, scope)
        function = self.functions.get(node.name)
        if function is None:
            raise EvalError(f"function not supported: {node.name}")
        if not function.accepts_unknown:
            unknown = first_unknown(*args) if function.accepts_inside else find_unknown(args)
            if unknown is not None:
                return unknown
        try:
            result = function(*args)
            if isinstance(result, int):
                checked_size(result)
            return result
        except (ValueError, TypeError, IndexError, KeyError, OverflowError) as exc:
            raise EvalError(f"{node.name}: {exc}") from exc

    def _special(self, node: Call, scope: Scope, ctx: _Context) -> HclValue:
        if node.name == "can":
            if len(node.args) != 1:
                raise EvalError("can: needs exactly one argument")
            try:
                value = self.eval_node(node.args[0], scope, ctx)
            except EvalError:
                return False
            return value if isinstance(value, Unknown) else True
        if not node.args:
            raise EvalError("try: needs at least one argument")
        errors: list[str] = []
        for arg in node.args:
            try:
                value = self.eval_node(arg, scope, ctx)
            except EvalError as exc:
                errors.append(str(exc))
                continue
            return value
        raise EvalError("try: no argument could be evaluated: " + "; ".join(errors))

    def _file_call(
        self, sandbox: Sandbox, name: str, args: list[HclValue], scope: Scope
    ) -> HclValue:
        unknown = find_unknown(args)
        if unknown is not None:
            return unknown
        if not args or not isinstance(args[0], str):
            raise EvalError(f"{name}: first argument must be a path string")
        base = sandbox.root / str(scope.path.get("cwd", "."))
        if name == "fileexists":
            return sandbox.exists(args[0], base)
        text = sandbox.read_text(args[0], base)
        if name == "file" or isinstance(text, Unknown):
            return text
        if len(args) != 2 or not isinstance(args[1], dict):
            raise EvalError("templatefile: second argument must be an object of variables")
        template = TemplateParser(quote_template(text)[1:-1], parse_expression).parse()
        inner = Scope(names=args[1], path=scope.path)
        return render(template, lambda n, s: self.eval_node(n, s, _Context()), inner)
