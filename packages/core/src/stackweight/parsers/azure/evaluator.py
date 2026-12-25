"""Evaluate the expressions of ARM templates and Bicep files.

Values are plain JSON values, :class:`~.blanks.Blank` for what is not known before
deployment, strings with blank tokens inside, and :class:`Dynamic` objects for resources and
modules. An expression Azure would reject raises :class:`~.blanks.EvalError`; the caller
turns it into an unknown with that reason, so one mistake never stops a parse.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Final, Protocol

from stackweight.parsers.azure.blanks import Blank, Blanks, EvalError, LimitReached, has_token
from stackweight.parsers.azure.limits import MAX_ITEMS, MAX_STEPS, MAX_TEXT
from stackweight.parsers.azure.nodes import (
    Array,
    Binary,
    Call,
    Conditional,
    CopyLoop,
    Failure,
    For,
    Index,
    Interpolated,
    Lambda,
    Literal,
    Local,
    Member,
    Name,
    Nested,
    Node,
    Object,
    Spread,
    Unary,
)

__all__ = [
    "MISSING",
    "Closure",
    "Deferred",
    "Dynamic",
    "Env",
    "Evaluator",
    "Scope",
    "UserFunction",
    "get_member",
    "type_name",
]

type Value = Any


class _Missing:
    """The marker for a property that is not there."""

    def __repr__(self) -> str:
        """Name the marker in messages."""
        return "MISSING"


MISSING: Final = _Missing()


class Dynamic:
    """A value whose properties are worked out when they are read: a resource or a module."""

    def member(self, name: str) -> Value:
        """Return one property, or :data:`MISSING`."""
        raise NotImplementedError

    def invoke(self, name: str, _args: list[Value]) -> Value:
        """Call a method such as ``listKeys``."""
        raise EvalError(f"{name} cannot be called here")

    def nested(self, name: str) -> Value:
        """Return a resource declared inside this one."""
        raise EvalError(f"no resource {name} is declared here")

    def plain(self) -> Value:
        """Return everything that is known as a plain value."""
        raise NotImplementedError


class InstanceLike(Dynamic):
    """A list of resources, read by number even when the number is not known."""

    def at(self, key: Value) -> Value:
        """Return one of them, or :data:`MISSING`."""
        raise NotImplementedError


class Deferred:
    """A name whose value is worked out only when an expression reads it."""

    def resolve(self) -> Value:
        """Return the value."""
        raise NotImplementedError


@dataclass(frozen=True, slots=True)
class UserFunction:
    """A function a template defines: its parameters, body and the scope its names come from."""

    params: tuple[str, ...]
    body: Node
    scope: Scope


class Scope(Protocol):
    """Where names are looked up: a deployment, or a file that only exports values."""

    def symbol(self, name: str, env: Env) -> Value:
        """Return what a Bicep identifier names."""
        ...

    def parameter(self, name: str) -> Value:
        """Return a parameter."""
        ...

    def variable(self, name: str) -> Value:
        """Return a variable."""
        ...

    def function(self, name: str) -> UserFunction | None:
        """Return a function the template defines."""
        ...

    def namespace(self, name: str) -> Scope | None:
        """Return the scope behind ``import * as name``."""
        ...

    def context(self, name: str, args: list[Value], env: Env) -> Value:
        """Call a function that depends on the deployment, or return ``NotImplemented``."""
        ...


@dataclass(frozen=True, slots=True)
class Env:
    """The scope of an expression with its lambda variables and loop positions.

    ``copies`` maps the name of each ARM copy loop to the current index; ``""`` is the
    outermost one.
    """

    scope: Scope
    names: Mapping[str, Value] = field(default_factory=dict)
    copies: Mapping[str, Value] = field(default_factory=dict)

    def with_names(self, names: Mapping[str, Value]) -> Env:
        """Return a copy with more lambda variables."""
        return Env(self.scope, {**self.names, **names}, self.copies)

    def with_copy(self, name: str, index: Value) -> Env:
        """Return a copy inside one round of a copy loop.

        ``copyIndex()`` without a name is the position in the loop of the resource, also
        inside a loop on one of its properties.
        """
        return Env(self.scope, self.names, {"": index, **self.copies, name.lower(): index})


@dataclass(frozen=True, slots=True)
class Closure:
    """A lambda with the names it can see."""

    params: tuple[str, ...]
    body: Node
    env: Env
    evaluator: Evaluator

    def __call__(self, *args: Value) -> Value:
        """Apply the lambda. Arguments past its parameters are dropped (the optional index)."""
        if len(self.params) > len(args):
            raise EvalError(f"a lambda takes {len(self.params)} values, got {len(args)}")
        names = dict(zip(self.params, args, strict=False))
        return self.evaluator.eval(self.body, self.env.with_names(names))


type Function = Callable[[Evaluator, list[Value]], Value]


@dataclass(frozen=True, slots=True)
class Builtin:
    """A built-in function.

    Attributes:
        name: Its name, as documented.
        call: The implementation.
        low: Fewest arguments.
        high: Most arguments, ``None`` for any number.
        blanks: What happens when an argument is not known: ``none`` gives an unknown
            result when a blank is anywhere in the arguments, ``inside`` passes blanks that
            are inside strings, lists and objects, and ``any`` passes all of them.
        text: Whether the result is text, so an identity (a subscription id) in the
            arguments gives an identity and not a real unknown.
    """

    name: str
    call: Function
    low: int
    high: int | None
    blanks: str = "none"
    text: bool = False


def _null_safe(node: Member | Index) -> bool:
    """Whether ``null`` ends the chain here: after ``.?`` or ``[?`` the rest is not read."""
    link: Node = node
    while isinstance(link, Member | Index):
        if link.safe:
            return True
        link = link.target
    return False


class Evaluator:
    """Evaluates syntax trees, counting the work done against the limits."""

    def __init__(self, blanks: Blanks, functions: Mapping[str, Builtin]) -> None:
        """Evaluate with ``functions``, keyed by lower-case name."""
        self.blanks = blanks
        self.functions = functions
        self.steps = 0
        self._handlers: dict[type, Callable[[Any, Env], Value]] = {
            Literal: self._literal,
            Failure: self._failure,
            Interpolated: self._interpolated,
            Name: self._name,
            Local: self._local,
            Call: self._call,
            Member: self._member,
            Nested: self._nested,
            Index: self._index,
            Unary: self._unary,
            Binary: self._binary,
            Conditional: self._conditional,
            Lambda: self._lambda,
            Object: self._object,
            Array: self._array,
            For: self._for,
            CopyLoop: self._copy,
        }
        self._special: dict[str, Callable[[Call, Env], Value]] = {
            "if": self._if,
            "and": self._and,
            "or": self._or,
            "coalesce": self._coalesce,
            "copyindex": self._copy_index,
            "any": lambda node, env: self.eval(node.args[0], env),
            "nameof": self._nameof,
            "parameters": self._parameters,
            "variables": self._variables,
        }

    # Entry points

    def eval(self, node: Node, env: Env) -> Value:
        """Evaluate one node.

        Raises:
            EvalError: When Azure would reject the expression.
        """
        self.steps += 1
        if self.steps > MAX_STEPS:
            raise LimitReached("the template needs more work than this version allows")
        return self._handlers[type(node)](node, env)

    def attempt(self, node: Node, env: Env) -> Value:
        """Evaluate one node; an expression Azure would reject becomes a blank."""
        try:
            return self.eval(node, env)
        except EvalError as exc:
            return failed(str(exc))
        except RecursionError:
            return failed("the expression is nested too deeply")

    def call(self, name: str, args: list[Value], env: Env | None = None) -> Value:
        """Call a built-in function with evaluated arguments."""
        builtin = self.functions.get(name.lower())
        if builtin is None:
            if env is not None:
                value = env.scope.context(name, args, env)
                if value is not NotImplemented:
                    return value
            raise EvalError(f"function {name} is not supported")
        if len(args) < builtin.low or (builtin.high is not None and len(args) > builtin.high):
            raise EvalError(f"{name} takes other arguments than these {len(args)}")
        args = [a.plain() if isinstance(a, Dynamic) else a for a in args]
        if builtin.blanks != "any":
            blank = self._blocked(builtin, args)
            if blank is not None:
                return blank
        try:
            return self.checked(builtin.call(self, args))
        except (ValueError, TypeError, KeyError, IndexError, ArithmeticError) as exc:
            raise EvalError(f"{name}: {exc}") from None

    def _blocked(self, builtin: Builtin, args: list[Value]) -> Blank | None:
        """Return the unknown result when an argument the function needs is not known."""
        if builtin.blanks == "none":
            found = self.blanks.find(args) if _may_hold_blank(args) else []
        else:
            found = [a for a in args if isinstance(a, Blank)]
        if not found:
            return None
        return self.unknown(builtin.name, args, found, text=builtin.text)

    def unknown(
        self, name: str, args: Iterable[Value], found: Iterable[Blank], *, text: bool = False
    ) -> Blank:
        """Return the unknown result of a function; only text keeps being an identity."""
        blank = self.blanks.derived(name, [a for a in args if not callable(a)], found)
        if blank.identity and not text:
            reasons = blank.reasons or frozenset({f"{blank.text} is known only in Azure"})
            return Blank(blank.key, blank.text, reasons, blank.params, blank.refs)
        return blank

    def checked(self, value: Value) -> Value:
        """Hold a result to the size limits, and unwrap a string that is one blank."""
        if isinstance(value, str):
            if len(value) > MAX_TEXT:
                raise LimitReached("an expression builds a text that is too long")
            return self.blanks.value(value)
        if isinstance(value, list | dict) and len(value) > MAX_ITEMS:
            raise LimitReached("an expression builds a list that is too long")
        return value

    # Literals and strings

    def _literal(self, node: Literal, _env: Env) -> Value:
        return node.value

    def _failure(self, node: Failure, _env: Env) -> Value:
        raise EvalError(node.reason)

    def _interpolated(self, node: Interpolated, env: Env) -> Value:
        parts = [p if isinstance(p, str) else self.text(self.eval(p, env)) for p in node.parts]
        return self.checked("".join(parts))

    def text(self, value: Value) -> str:
        """Write a value as text, as ``string()`` and interpolation do."""
        if isinstance(value, str):
            return value
        if isinstance(value, Blank):
            return self.blanks.token(value)
        if isinstance(value, bool):
            return "True" if value else "False"
        if isinstance(value, int):
            return str(value)
        if value is None:
            return ""
        found = self.call("string", [value])
        return self.blanks.token(found) if isinstance(found, Blank) else str(found)

    # Names

    def _name(self, node: Name, env: Env) -> Value:
        if node.name in env.names:
            value = env.names[node.name]
            return value.resolve() if isinstance(value, Deferred) else value
        return env.scope.symbol(node.name, env)

    def _local(self, node: Local, env: Env) -> Value:
        for name, value in env.names.items():
            if name.lower() == node.name.lower():
                return value
        raise EvalError(f"lambda variable {node.name} is not defined")

    def _parameters(self, node: Call, env: Env) -> Value:
        name = self._one_text(node, env)
        if name in env.names:  # inside a user function its own parameters come first
            return env.names[name]
        return env.scope.parameter(name)

    def _variables(self, node: Call, env: Env) -> Value:
        return env.scope.variable(self._one_text(node, env))

    def _one_text(self, node: Call, env: Env) -> str:
        if len(node.args) != 1:
            raise EvalError(f"{node.name} takes one name")
        value = self.eval(node.args[0], env)
        if not isinstance(value, str) or has_token(value):
            raise EvalError(f"{node.name} needs a name that is known")
        return value

    def _nameof(self, node: Call, _env: Env) -> Value:
        arg = node.args[0] if node.args else None
        match arg:
            case Name(name=name) | Member(name=name) | Nested(name=name):
                return name
            case Index(key=Literal(value=str() as text)):
                return text
            case _:
                raise EvalError("nameof takes a name")

    # Members and items

    def _member(self, node: Member, env: Env) -> Value:
        target = self.eval(node.target, env)
        if target is None and _null_safe(node):
            return None
        value = self.member(target, node.name)
        if value is MISSING:
            if node.safe:
                return None
            raise EvalError(f"there is no property {node.name}")
        return value

    def member(self, target: Value, name: str) -> Value:
        """Return a property of an object, resource or unknown value."""
        if isinstance(target, Blank):
            return Blank(
                f"{target.key}.{name.lower()}",
                f"{target.text}.{name}",
                target.reasons,
                target.params,
                frozenset((ref, f"{attr}.{name}" if attr else name) for ref, attr in target.refs),
            )
        if isinstance(target, Dynamic):
            return target.member(name)
        if isinstance(target, Mapping):
            return get_member(target, name)
        if target is None:
            raise EvalError(f"the value that should hold {name} is null")
        raise EvalError(f"{type_name(target)} has no property {name}")

    def _nested(self, node: Nested, env: Env) -> Value:
        target = self.eval(node.target, env)
        if not isinstance(target, Dynamic):
            raise EvalError(f"no resource {node.name} is declared here")
        return target.nested(node.name)

    def _index(self, node: Index, env: Env) -> Value:
        target = self.eval(node.target, env)
        key = self.eval(node.key, env)
        if target is None and _null_safe(node):
            return None
        value = self.item(target, key, from_end=node.from_end)
        if value is MISSING:
            if node.safe:
                return None
            raise EvalError(f"there is no item {self.blanks.show(str(key))}")
        return value

    def item(self, target: Value, key: Value, *, from_end: bool = False) -> Value:
        """Return ``target[key]`` or :data:`MISSING`."""
        if isinstance(target, Blank):
            return self.member(target, self.blanks.show(self.text(key)))
        if isinstance(target, InstanceLike):
            return target.at(key)
        if isinstance(key, Blank) or (isinstance(key, str) and has_token(key)):
            found = [key] if isinstance(key, Blank) else self.blanks.within(key)
            whole = target.plain() if isinstance(target, Dynamic) else target
            return self.unknown("item", [whole, key], found)
        if isinstance(target, list):
            if not isinstance(key, int) or isinstance(key, bool):
                raise EvalError(f"a list is read by number, not by {type_name(key)}")
            position = len(target) - key if from_end else key
            return target[position] if 0 <= position < len(target) else MISSING
        if isinstance(target, Dynamic | Mapping):
            if isinstance(target, Dynamic) and isinstance(key, int):
                key = str(key)
            if not isinstance(key, str):
                raise EvalError(f"an object is read by name, not by {type_name(key)}")
            return self.member(target, key)
        raise EvalError(f"{type_name(target)} has no items")

    # Operators

    def _unary(self, node: Unary, env: Env) -> Value:
        value = self.eval(node.operand, env)
        if node.op == "!":
            return self.call("not", [value])
        if node.op == "-":
            return self.call("sub", [0, value])
        return value

    def _binary(self, node: Binary, env: Env) -> Value:
        match node.op:
            case "&&":
                return self._logic((node.left, node.right), env, stop=False)
            case "||":
                return self._logic((node.left, node.right), env, stop=True)
            case "??":
                left = self.eval(node.left, env)
                return self.eval(node.right, env) if left is None else left
            case _:
                args = [self.eval(node.left, env), self.eval(node.right, env)]
                return self.call(_OPERATORS[node.op], args)

    def _and(self, node: Call, env: Env) -> Value:
        return self._logic(node.args, env, stop=False)

    def _or(self, node: Call, env: Env) -> Value:
        return self._logic(node.args, env, stop=True)

    def _logic(self, parts: Iterable[Node], env: Env, *, stop: bool) -> Value:
        """``and`` stops at false and ``or`` at true, even past a value that is not known."""
        open_: list[Blank] = []
        for part in parts:
            value = self.eval(part, env)
            if isinstance(value, Blank):
                open_.append(value)
            elif not isinstance(value, bool):
                raise EvalError(f"expected true or false, got {type_name(value)}")
            elif value is stop:
                return stop
        if open_:
            return self.unknown("or" if stop else "and", open_, open_)
        return not stop

    def _coalesce(self, node: Call, env: Env) -> Value:
        for arg in node.args:
            value = self.eval(arg, env)
            if value is not None:
                return value
        return None

    def _if(self, node: Call, env: Env) -> Value:
        if len(node.args) != 3:
            raise EvalError("if takes a condition and two values")
        return self._choose(*node.args, env)

    def _conditional(self, node: Conditional, env: Env) -> Value:
        return self._choose(node.condition, node.then, node.other, env)

    def _choose(self, condition: Node, then: Node, other: Node, env: Env) -> Value:
        flag = self.eval(condition, env)
        if isinstance(flag, Blank):
            choices = [self.attempt(then, env), self.attempt(other, env)]
            plain = [c.plain() if isinstance(c, Dynamic) else c for c in choices]
            if plain[0] == plain[1]:
                return choices[0]
            return self.unknown("if", [flag, *plain], [flag, *_direct(plain)])
        if not isinstance(flag, bool):
            raise EvalError(f"a condition must be true or false, not {type_name(flag)}")
        return self.eval(then if flag else other, env)

    # Calls

    def _call(self, node: Call, env: Env) -> Value:
        name = node.name
        if node.target is not None:
            found = self._call_target(node, node.target, env)
            if found is not NotImplemented:
                return found
        else:
            user = env.scope.function(name)
            if user is not None:
                return self.apply(name, user, [self.eval(a, env) for a in node.args])
        special = self._special.get(name.lower())
        if special is not None:
            return special(node, env)
        return self.call(name, [self.eval(a, env) for a in node.args], env)

    def _call_target(self, node: Call, target: Node, env: Env) -> Value:
        """Call a function on an import, a resource, or the ``az`` and ``sys`` namespaces."""
        if isinstance(target, Name) and target.name not in env.names:
            space = env.scope.namespace(target.name)
            if space is not None:
                user = space.function(node.name)
                if user is None:
                    raise EvalError(f"{target.name} has no function {node.name}")
                return self.apply(node.name, user, [self.eval(a, env) for a in node.args])
            if target.name in ("az", "sys", "this"):
                return NotImplemented
        value = self.eval(target, env)
        args = [self.eval(a, env) for a in node.args]
        if isinstance(value, Dynamic):
            return value.invoke(node.name, args)
        if isinstance(value, Blank):
            return self.member(value, node.name)
        raise EvalError(f"{type_name(value)} has no function {node.name}")

    def apply(self, name: str, user: UserFunction, args: list[Value]) -> Value:
        """Call a function the template defines."""
        if len(args) != len(user.params):
            raise EvalError(f"{name} takes {len(user.params)} values, got {len(args)}")
        return self.eval(user.body, Env(user.scope, dict(zip(user.params, args, strict=True))))

    def _copy_index(self, node: Call, env: Env) -> Value:
        args = [self.eval(a, env) for a in node.args]
        name = args.pop(0).lower() if args and isinstance(args[0], str) else ""
        if name not in env.copies:
            raise EvalError(f"copyIndex is used outside the loop {name}".rstrip())
        index = env.copies[name]
        return self.call("add", [index, args[0]]) if args else index

    def _lambda(self, node: Lambda, env: Env) -> Value:
        return Closure(node.params, node.body, env, self)

    # Collections

    def _object(self, node: Object, env: Env) -> Value:
        out: dict[str, Value] = {}
        for item in node.items:
            if isinstance(item, Spread):
                value = self.eval(item.value, env)
                if isinstance(value, Dynamic):
                    value = value.plain()
                if isinstance(value, Blank):
                    return value
                if not isinstance(value, Mapping):
                    raise EvalError(f"only an object can be spread here, not {type_name(value)}")
                out.update(value)
                continue
            key = item.key if isinstance(item.key, str) else self.text(self.eval(item.key, env))
            out[key] = self.eval(item.value, env)
        return out

    def _array(self, node: Array, env: Env) -> Value:
        out: list[Value] = []
        for item in node.items:
            if not isinstance(item, Spread):
                out.append(self.eval(item, env))
                continue
            value = self.eval(item.value, env)
            if isinstance(value, Blank):
                return value
            if not isinstance(value, list):
                raise EvalError(f"only a list can be spread here, not {type_name(value)}")
            out.extend(value)
        return self.checked(out)

    def rounds(self, node: For, env: Env) -> list[Env] | Blank:
        """Return the scope of each round of a ``for``, or the blank its length depends on."""
        source = self.eval(node.source, env)
        if isinstance(source, Dynamic):
            source = source.plain()
        if isinstance(source, Blank):
            return source
        if not isinstance(source, list):
            raise EvalError(f"a loop needs a list, not {type_name(source)}")
        out = []
        for position, item in enumerate(source):
            names = {node.item: item}
            if node.index is not None:
                names[node.index] = position
            out.append(env.with_names(names))
        return out

    def _for(self, node: For, env: Env) -> Value:
        rounds = self.rounds(node, env)
        if isinstance(rounds, Blank):
            return self.unknown("for", [rounds], [rounds])
        out = []
        for inner in rounds:
            if node.condition is not None:
                keep = self.eval(node.condition, inner)
                if isinstance(keep, Blank):
                    return self.unknown("for", [keep], [keep])
                if keep is not True:
                    continue
            out.append(self.eval(node.body, inner))
        return self.checked(out)

    def _copy(self, node: CopyLoop, env: Env) -> Value:
        count = self.eval(node.count, env)
        if isinstance(count, Blank):
            return self.unknown("copy", [count], [count])
        if not isinstance(count, int) or isinstance(count, bool) or count < 0:
            raise EvalError(f"the count of loop {node.name} is not a number")
        if count > MAX_ITEMS:
            raise LimitReached(f"loop {node.name} repeats too often")
        name, copies = node.name.lower(), env.copies
        # As ``with_copy``, but without folding the name again in every round.
        outer = "" in copies
        out: list[Value] = []
        for index in range(count):
            inside = {**copies, name: index}
            if not outer:
                inside[""] = index
            out.append(self.eval(node.body, Env(env.scope, env.names, inside)))
        return out


_OPERATORS: Final = {
    "+": "add",
    "-": "sub",
    "*": "mul",
    "/": "div",
    "%": "mod",
    "==": "equals",
    "!=": "notequals",
    "=~": "equalsignorecase",
    "!~": "notequalsignorecase",
    "<": "less",
    "<=": "lessorequals",
    ">": "greater",
    ">=": "greaterorequals",
}


def failed(reason: str) -> Blank:
    """Return the unknown value of an expression Azure would reject."""
    return Blank(key=f"error:{reason}", text="?", reasons=frozenset({reason}))


def get_member(target: Mapping[str, Value], name: str) -> Value:
    """Read a property; Azure compares names without case. Returns :data:`MISSING` for none."""
    if name in target:
        return target[name]
    wanted = name.lower()
    for key, value in target.items():
        if isinstance(key, str) and key.lower() == wanted:
            return value
    return MISSING


def type_name(value: object) -> str:
    """Return the name templates use for a value's type."""
    match value:
        case None:
            return "null"
        case bool():
            return "a bool"
        case int() | float():
            return "a number"
        case str():
            return "a string"
        case list():
            return "a list"
        case _:
            return "an object"


def _direct(values: Iterable[Value]) -> list[Blank]:
    return [v for v in values if isinstance(v, Blank)]


def _may_hold_blank(args: Iterable[Value]) -> bool:
    """Cheap check that spares scanning plain text and numbers."""
    for arg in args:
        if isinstance(arg, str):
            if has_token(arg):
                return True
        elif arg is not None and not isinstance(arg, bool | int | float):
            return True
    return False
