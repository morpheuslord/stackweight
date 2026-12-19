"""Sandboxed Jinja templating for Ansible values.

Templates in an uploaded playbook are hostile. They run in Jinja's
``ImmutableSandboxedEnvironment`` with these extra limits:

- no lookups: ``lookup()`` and ``query()`` return ``Unknown("lookup not evaluated: ...")``
  and never read files, the environment or the network;
- no includes, imports, macros, call blocks, recursive loops or nested ``for`` loops, and a
  template length limit, so a template cannot recurse or loop without bound;
- only the filters in :mod:`.filters`, string and list repetition, powers and ``range`` are
  size-limited, output is capped while it is produced, and each render has a time budget;
- any attribute the sandbox refuses (``__class__`` and the like) ends the render with
  ``Unknown("template blocked: ...")``.

Values that cannot be known (undefined variables, vault-encrypted values, registered results,
lookups) make the rendered value ``Unknown`` with a reason; nothing is guessed.
"""

from __future__ import annotations

import math
import re
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from functools import wraps
from typing import Any, NoReturn, cast

from jinja2 import nodes
from jinja2.exceptions import SecurityError, TemplateError, TemplateSyntaxError
from jinja2.runtime import StrictUndefined, Undefined
from jinja2.sandbox import ImmutableSandboxedEnvironment
from jinja2.utils import missing

from stackweight.models.values import JSONValue, Unknown
from stackweight.parsers.ansible.filters import (
    ANSIBLE_FILTERS,
    JINJA_FILTERS,
    LAZY_FILTERS,
    FilterBlocked,
    checked_join,
    checked_replace,
)
from stackweight.yamlsafe import UnsafeText

type Rendered = JSONValue | Unknown | list[Rendered] | dict[str, Rendered]
"""A rendered value: plain data, with ``Unknown`` wherever a part could not be known."""

OMIT = "__stackweight_omit_placeholder__"
"""The value of Ansible's ``omit``; arguments equal to it are dropped by the caller."""

MAX_TEMPLATE_CHARS = 65_536
MAX_RENDER_CHARS = 1_048_576
MAX_RANGE = 10_000
MAX_VARIABLE_DEPTH = 50
RENDER_SECONDS = 2.0
"""Time budget for one top-level render, including the variables it reads."""

_BLOCKED_NODES: dict[type[nodes.Node], str] = {
    nodes.Macro: "macro",
    nodes.CallBlock: "call block",
    nodes.Include: "include",
    nodes.Import: "import",
    nodes.FromImport: "import",
    nodes.Extends: "extends",
}
_MISSING_FILTER = re.compile(r"No (filter|test) named '([^']+)'")
_WIDE_FORMAT = re.compile(r"[%{][^%{}]*\d{5,}")
_RESULT = "__stackweight_result"
_CONCAT = "__stackweight_concat"
_STR_METHODS = frozenset(
    {
        "capitalize", "count", "endswith", "find", "format", "index", "isalnum", "isalpha",
        "isdigit", "islower", "isspace", "isupper", "join", "lower", "lstrip", "partition",
        "replace", "rfind", "rpartition", "rsplit", "rstrip", "split", "splitlines",
        "startswith", "strip", "title", "upper",
    }
)  # fmt: skip


class _UnknownUsed(Exception):
    def __init__(self, unknown: Unknown) -> None:
        super().__init__(unknown.reason_text())
        self.unknown = unknown


class _Blocked(Exception):
    pass


class _Missing(StrictUndefined):
    """An undefined name: ``default`` replaces it, any other use makes the value unknown."""

    def _fail_with_undefined_error(self, *_args: Any, **_kwargs: Any) -> NoReturn:  # noqa: ANN401
        if self._undefined_exception is SecurityError:
            raise _Blocked(f"template blocked: {self._undefined_hint}")
        name = str(self._undefined_name)
        if self._undefined_obj is not missing:
            raise _UnknownUsed(Unknown.of(f"undefined attribute: {name}"))
        if name.startswith("ansible_") or name in ("hostvars", "groups"):
            raise _UnknownUsed(Unknown.of(f"runtime fact not available: {name}"))
        raise _UnknownUsed(Unknown.of(f"undefined variable: {name}"))

    def __getattr__(self, name: str) -> Any:  # noqa: ANN401
        if name.startswith("__"):
            raise AttributeError(name)
        return self

    def __getitem__(self, _key: object) -> Any:  # noqa: ANN401
        return self

    def _fail(self, *_args: object, **_kwargs: object) -> NoReturn:
        self._fail_with_undefined_error()

    # Jinja binds these to the base class's error method; send them through ours.
    __str__ = __iter__ = __len__ = __bool__ = __int__ = __float__ = _fail
    __eq__ = __ne__ = __lt__ = __le__ = __gt__ = __ge__ = __contains__ = _fail
    __add__ = __radd__ = __sub__ = __rsub__ = __mul__ = __rmul__ = _fail
    __truediv__ = __rtruediv__ = __floordiv__ = __rfloordiv__ = __mod__ = __rmod__ = _fail
    __pow__ = __rpow__ = __neg__ = __pos__ = __call__ = __complex__ = __abs__ = _fail
    __hash__ = None  # type: ignore[assignment]


class UnknownValue:
    """A defined value that cannot be known; any use makes the rendered value unknown."""

    __slots__ = ("unknown",)

    def __init__(self, unknown: Unknown) -> None:
        """Wrap ``unknown``."""
        self.unknown = unknown

    def _fail(self, *_args: object, **_kwargs: object) -> NoReturn:
        raise _UnknownUsed(self.unknown)

    def __getattr__(self, name: str) -> UnknownValue:
        """Return the same unknown for any attribute, so chains stay unknown."""
        if name.startswith("__"):
            raise AttributeError(name)
        return self

    def __getitem__(self, _key: object) -> UnknownValue:
        """Return the same unknown for any item, so chains stay unknown."""
        return self

    __str__ = __iter__ = __len__ = __bool__ = __int__ = __float__ = _fail
    __eq__ = __ne__ = __lt__ = __le__ = __gt__ = __ge__ = __contains__ = _fail
    __add__ = __radd__ = __sub__ = __rsub__ = __mul__ = __rmul__ = _fail
    __truediv__ = __rtruediv__ = __floordiv__ = __mod__ = __rmod__ = __pow__ = _fail
    __neg__ = __pos__ = __call__ = __format__ = _fail
    __hash__ = None  # type: ignore[assignment]


def _lookup(name: object = "?", *_args: object, **_kwargs: object) -> UnknownValue:
    return UnknownValue(Unknown.of(f"lookup not evaluated: {name}"))


class _Environment(ImmutableSandboxedEnvironment):
    intercepted_binops = frozenset({"*", "**", "+", "%"})

    def __init__(self) -> None:
        # The optimiser folds constants at compile time, outside the limits below; keep it off.
        super().__init__(
            undefined=_Missing, autoescape=False, keep_trailing_newline=True, optimized=False
        )
        self.deadline = math.inf
        self.globals.clear()
        self.globals.update(
            {
                "range": self._range,
                "dict": dict,
                "lookup": _lookup,
                "query": _lookup,
                "q": _lookup,
                "omit": OMIT,
                "true": True,
                "false": False,
            }
        )
        kept = {k: v for k, v in self.filters.items() if k in JINJA_FILTERS}
        kept["mandatory"] = lambda value, _msg=None: value
        kept[_CONCAT] = _concat
        self.filters = {
            name: self._guard(name, f) for name, f in {**kept, **ANSIBLE_FILTERS}.items()
        }

    def tick(self) -> None:
        if time.monotonic() > self.deadline:
            msg = "template blocked: render took longer than the time budget"
            raise _Blocked(msg)

    def _range(self, *args: int) -> range:
        self.tick()
        result = range(*args)
        if len(result) > MAX_RANGE:
            msg = f"template blocked: range longer than {MAX_RANGE}"
            raise _Blocked(msg)
        return result

    def _guard(self, name: str, func: Callable[..., Any]) -> Callable[..., Any]:
        lazy = name in LAZY_FILTERS

        @wraps(func)
        def guarded(*args: Any, **kwargs: Any) -> Any:  # noqa: ANN401
            self.tick()
            if not lazy:
                for arg in (*args, *kwargs.values()):
                    _raise_if_unknown(arg)
            try:
                return to_jinja(func(*args, **kwargs))
            except FilterBlocked as exc:
                raise _Blocked(f"template blocked: {name}: {exc}") from None

        return guarded  # wraps() keeps Jinja's pass_context and pass_environment marks

    def call_binop(self, context: Any, operator: str, left: Any, right: Any) -> Any:  # noqa: ANN401
        self.tick()
        _raise_if_unknown(left)
        _raise_if_unknown(right)
        if operator == "*":
            sized = left if isinstance(left, str | list) else right
            times = right if sized is left else left
            if isinstance(sized, str | list) and isinstance(times, int):
                _limit(len(sized) * times)
        elif operator == "**" and isinstance(right, int | float) and abs(right) > 1024:
            msg = "template blocked: exponent too large"
            raise _Blocked(msg)
        elif operator == "+" and isinstance(left, str | list) and isinstance(right, str | list):
            _limit(len(left) + len(right))
        elif operator == "%" and isinstance(left, str) and _WIDE_FORMAT.search(left):
            msg = "template blocked: format width too large"
            raise _Blocked(msg)
        return super().call_binop(context, operator, left, right)

    def getattr(self, obj: Any, attribute: str) -> Any:  # noqa: ANN401
        self.tick()
        return super().getattr(obj, attribute)

    def getitem(self, obj: Any, argument: Any) -> Any:  # noqa: ANN401
        self.tick()
        return super().getitem(obj, argument)

    def call(__self, __context: Any, __obj: Any, *args: Any, **kwargs: Any) -> Any:  # noqa: ANN401
        __self.tick()
        owner = getattr(__obj, "__self__", None)
        if isinstance(owner, str | bytes) and getattr(__obj, "__name__", "") not in _STR_METHODS:
            msg = f"template blocked: str.{getattr(__obj, '__name__', '?')} not allowed"
            raise _Blocked(msg)
        for arg in (*args, *kwargs.values()):
            _raise_if_unknown(arg)
            if isinstance(arg, int) and abs(arg) > MAX_RENDER_CHARS:
                msg = "template blocked: number argument too large"
                raise _Blocked(msg)
        try:
            if isinstance(owner, str) and __obj.__name__ == "replace":
                return checked_replace(owner, *args, **kwargs)
            if isinstance(owner, str) and __obj.__name__ == "join":
                return checked_join(args[0] if args else (), owner)
        except FilterBlocked as exc:
            raise _Blocked(f"template blocked: str.{__obj.__name__}: {exc}") from None
        result = super().call(__context, __obj, *args, **kwargs)
        if isinstance(result, str | list):
            _limit(len(result))
        return result

    def wrap_str_format(self, value: Any) -> Callable[..., str] | None:  # noqa: ANN401
        wrapped = super().wrap_str_format(value)
        if wrapped is None:
            return None
        if _WIDE_FORMAT.search(str(value.__self__)):
            msg = "template blocked: format width too large"
            raise _Blocked(msg)
        return wrapped

    def unsafe_undefined(self, obj: Any, attribute: str) -> Undefined:  # noqa: ANN401
        msg = f"template blocked: unsafe attribute {attribute} of {type(obj).__name__}"
        raise _Blocked(msg)


def _concat(parts: list[Any]) -> str:
    texts: list[str] = []
    size = 0
    for part in parts:
        text = str(part)
        size += len(text)
        _limit(size)
        texts.append(text)
    return "".join(texts)


def _limit(size: int) -> None:
    if size > MAX_RENDER_CHARS:
        msg = f"template blocked: value larger than {MAX_RENDER_CHARS}"
        raise _Blocked(msg)


def _raise_if_unknown(value: object, depth: int = 0) -> None:
    if isinstance(value, UnknownValue):
        raise _UnknownUsed(value.unknown)
    if isinstance(value, Undefined):
        value._fail_with_undefined_error()
    if depth > 20:
        return
    if isinstance(value, dict):
        for item in value.values():
            _raise_if_unknown(item, depth + 1)
    elif isinstance(value, list | tuple):
        for item in value:
            _raise_if_unknown(item, depth + 1)


def to_jinja(value: object) -> Any:  # noqa: ANN401
    """Turn a rendered value into what templates see: ``Unknown`` becomes an unknown proxy."""
    if isinstance(value, Unknown):
        return UnknownValue(value)
    if isinstance(value, dict):
        return {k: to_jinja(v) for k, v in value.items()}
    if isinstance(value, list):
        return [to_jinja(v) for v in value]
    return value


def is_template(value: object) -> bool:
    """Whether ``value`` is text that holds Jinja syntax and is not marked ``!unsafe``."""
    return (
        isinstance(value, str)
        and not isinstance(value, UnsafeText)
        and ("{{" in value or "{%" in value or "{#" in value)
    )


class Templar:
    """Renders Ansible values against a set of variables, inside the sandbox."""

    def __init__(self, filters: Mapping[str, Callable[..., Any]] | None = None) -> None:
        """Create a templar.

        Args:
            filters: Extra filters to add, by name. The built-in set is
                :data:`~stackweight.parsers.ansible.filters.ANSIBLE_FILTERS` plus Jinja's safe
                filters.
        """
        self.env = _Environment()
        for name, func in (filters or {}).items():
            self.env.filters[name] = self.env._guard(name, func)
        self._compiled: dict[str, Any] = {}

    def render(self, value: object, variables: Mapping[str, Any]) -> Rendered:
        """Render ``value``, templating every string inside it.

        A string that is exactly one ``{{ expression }}`` returns the expression's native
        value; any other template renders to text. Variables are templated when read, so a
        variable may refer to others.

        Args:
            value: Plain data as loaded from YAML.
            variables: Variables by name, as loaded (not yet templated).

        Returns:
            The rendered value, with ``Unknown`` for any part that could not be known.
        """
        self.env.deadline = time.monotonic() + RENDER_SECONDS
        scope = _Scope(self, variables)
        return scope.render(value, ())

    def evaluate(self, expression: str, variables: Mapping[str, Any]) -> Rendered:
        """Evaluate a bare expression, as written in ``when``."""
        text = expression.strip()
        if not (text.startswith("{{") and text.endswith("}}")):
            text = "{{ " + text + " }}"
        return self.render(text, variables)

    def compile(self, source: str) -> tuple[Any, bool]:
        """Compile ``source``: (template, True) when it is a single expression."""
        cached = self._compiled.get(source)
        if cached is not None:
            return cached  # type: ignore[no-any-return]
        if len(source) > MAX_TEMPLATE_CHARS:
            msg = f"template blocked: template longer than {MAX_TEMPLATE_CHARS} characters"
            raise _Blocked(msg)
        tree = self.env.parse(source)
        _check_tree(tree)
        _guard_concat(tree)
        expression = _single_expression(tree)
        if expression is not None:
            body = [nodes.Assign(nodes.Name(_RESULT, "store"), expression, lineno=1)]
            compiled = (self.env.from_string(nodes.Template(body, lineno=1)), True)
        else:
            compiled = (self.env.from_string(tree), False)
        if len(self._compiled) > 4096:
            self._compiled.clear()
        self._compiled[source] = compiled
        return compiled


def _check_tree(tree: nodes.Template) -> None:
    for node in tree.find_all(tuple(_BLOCKED_NODES)):
        msg = f"template blocked: {_BLOCKED_NODES[type(node)]} not allowed"
        raise _Blocked(msg)
    for loop in tree.find_all(nodes.For):
        if loop.recursive or any(True for _ in loop.find_all(nodes.For)):
            msg = "template blocked: nested or recursive loops not allowed"
            raise _Blocked(msg)


def _guard_concat(tree: nodes.Node) -> None:
    """Send every ``~`` through a size-checked filter; Jinja joins them unchecked."""
    for node in tree.iter_child_nodes():
        _guard_concat(node)
    for field in node_fields(tree):
        value = getattr(tree, field)
        if isinstance(value, nodes.Concat):
            setattr(tree, field, _concat_filter(value))
        elif isinstance(value, list):
            setattr(
                tree,
                field,
                [_concat_filter(v) if isinstance(v, nodes.Concat) else v for v in value],
            )


def node_fields(node: nodes.Node) -> tuple[str, ...]:
    """Return the field names of a Jinja node."""
    return tuple(node.fields)


def _concat_filter(node: nodes.Concat) -> nodes.Filter:
    return nodes.Filter(
        nodes.List(node.nodes, lineno=node.lineno), _CONCAT, [], [], None, None, lineno=node.lineno
    )


def _single_expression(tree: nodes.Template) -> nodes.Expr | None:
    if len(tree.body) != 1 or not isinstance(tree.body[0], nodes.Output):
        return None
    parts = tree.body[0].nodes
    if len(parts) != 1 or isinstance(parts[0], nodes.TemplateData):
        return None
    return parts[0]


class _Scope(Mapping[str, Any]):
    """The variables one render sees, templated lazily and cached."""

    def __init__(self, templar: Templar, variables: Mapping[str, Any]) -> None:
        self.templar = templar
        self.env = templar.env
        self.variables = variables
        self.cache: dict[str, Any] = {}
        self.stack: tuple[str, ...] = ()

    def __getitem__(self, key: str) -> Any:  # noqa: ANN401
        if key in self.cache:
            return self.cache[key]
        if key not in self.variables:
            return self.env.globals[key]
        if key in self.stack:
            result: Any = UnknownValue(Unknown.of(f"variable refers to itself: {key}"))
        elif len(self.stack) >= MAX_VARIABLE_DEPTH:
            result = UnknownValue(Unknown.of(f"variables nested deeper than {MAX_VARIABLE_DEPTH}"))
        else:
            result = to_jinja(self.render(self.variables[key], (*self.stack, key)))
        self.cache[key] = result
        return result

    def __contains__(self, key: object) -> bool:
        return key in self.variables or key in self.env.globals

    def __iter__(self) -> Iterator[str]:
        return iter(self.variables)

    def __len__(self) -> int:
        return len(self.variables)

    def render(self, value: object, stack: tuple[str, ...]) -> Rendered:
        if isinstance(value, Unknown):
            return Unknown(value.reasons)
        if isinstance(value, dict):
            return {str(k): self.render(v, stack) for k, v in value.items()}
        if isinstance(value, list | tuple):
            return [self.render(v, stack) for v in value]
        if isinstance(value, UnsafeText):
            return str(value)
        if not is_template(value):
            return _plain(value)
        saved, self.stack = self.stack, stack
        try:
            return self._render_text(str(value))
        finally:
            self.stack = saved

    def _render_text(self, source: str) -> Rendered:
        try:
            template, native = self.templar.compile(source)
            context = template.new_context(self, shared=True)
            if native:
                for _ in template.root_render_func(context):
                    pass
                return _from_native(context.vars.get(_RESULT))
            out: list[str] = []
            size = 0
            for chunk in template.root_render_func(context):
                self.env.tick()
                size += len(chunk)
                _limit(size)
                out.append(chunk)
            return "".join(out)
        except _UnknownUsed as exc:
            return exc.unknown
        except _Blocked as exc:
            return Unknown.of(str(exc))
        except SecurityError as exc:
            return Unknown.of(f"template blocked: {exc}")
        except TemplateSyntaxError as exc:
            return _template_error(exc)
        except TemplateError as exc:
            return _template_error(exc)
        except Exception as exc:
            return Unknown.of(f"template error: {type(exc).__name__}")


def _template_error(exc: TemplateError) -> Unknown:
    match = _MISSING_FILTER.search(str(exc))
    if match:
        return Unknown.of(f"{match.group(1)} not supported: {match.group(2)}")
    if isinstance(exc, TemplateSyntaxError):
        return Unknown.of(f"template syntax error: line {exc.lineno}")
    return Unknown.of(f"template error: {type(exc).__name__}")


def _plain(value: object) -> Rendered:
    if value is None or isinstance(value, bool | int | str):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else Unknown.of("number is not finite")
    return str(value)


def _from_native(value: object, depth: int = 0) -> Rendered:
    if isinstance(value, UnknownValue):
        return value.unknown
    if isinstance(value, Undefined):
        try:
            value._fail_with_undefined_error()
        except _UnknownUsed as exc:
            return exc.unknown
    if depth > 100:
        return Unknown.of("template result nested too deeply")
    if isinstance(value, str):
        _limit(len(value))
        return str(value)
    if value is None or isinstance(value, bool | int | float):
        return _plain(value)
    if isinstance(value, Mapping):
        return {str(k): _from_native(v, depth + 1) for k, v in value.items()}
    if isinstance(value, list | tuple | range) or _is_iterator(value):
        items: list[Rendered] = []
        for item in cast("Iterable[object]", value):
            items.append(_from_native(item, depth + 1))
            _limit(len(items))
        return items
    return Unknown.of(f"template result is not data: {type(value).__name__}")


def _is_iterator(value: object) -> bool:
    return hasattr(value, "__next__") or type(value).__name__ in (
        "dict_items",
        "dict_keys",
        "dict_values",
    )


def find_unknown(value: Rendered) -> Unknown | None:
    """Return the merge of every ``Unknown`` inside ``value``, or ``None``."""
    if isinstance(value, Unknown):
        return value
    found: Unknown | None = None
    items = value.values() if isinstance(value, dict) else value if isinstance(value, list) else ()
    for item in items:
        inner = find_unknown(item)
        if inner is not None:
            found = inner if found is None else found.merge(inner)
    return found


def strip_unknown(value: Rendered) -> JSONValue:
    """Replace every ``Unknown`` inside ``value`` with ``None``."""
    if isinstance(value, Unknown):
        return None
    if isinstance(value, dict):
        return {k: strip_unknown(v) for k, v in value.items()}
    if isinstance(value, list):
        return [strip_unknown(v) for v in value]
    return value
