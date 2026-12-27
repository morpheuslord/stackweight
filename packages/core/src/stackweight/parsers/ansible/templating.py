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

import itertools
import math
import re
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from typing import Any, Final, cast

from jinja2 import nodes
from jinja2.exceptions import SecurityError, TemplateError, TemplateSyntaxError
from jinja2.runtime import Undefined

from stackweight.models.values import JSONValue, Unknown
from stackweight.parsers.ansible.sandbox import (
    CONCAT_FILTER,
    MAX_RANGE,
    MAX_RENDER_CHARS,
    OMIT,
    RenderTooLarge,
    SandboxEnvironment,
    TaskResult,
    TemplateBlocked,
    UnknownUsed,
    UnknownValue,
    limit_size,
    to_jinja,
)
from stackweight.yamlsafe import UnsafeText

__all__ = [
    "AFTER_APPLY",
    "MAX_RANGE",
    "MAX_RENDER_CHARS",
    "OMIT",
    "Rendered",
    "TaskResult",
    "Templar",
    "UnknownValue",
    "find_unknown",
    "is_template",
    "strip_unknown",
    "to_jinja",
    "without_omitted",
]

type Rendered = JSONValue | Unknown | list[Rendered] | dict[str, Rendered]
"""A rendered value: plain data, with ``Unknown`` wherever a part could not be known."""

MAX_TEMPLATE_CHARS = 65_536
"""Longest template text compiled."""

MAX_VALUES = 500_000
"""Most values a template's result may hold: a list of a list twice doubles with every variable."""
MAX_VARIABLE_DEPTH = 50
"""Deepest chain of variables that refer to other variables."""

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
_RESULT = "__stackweight_result"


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
        self.env = SandboxEnvironment()
        for name, func in (filters or {}).items():
            self.env.filters[name] = self.env.guard(name, func)
        self._compiled: dict[str, Any] = {}

    def render(self, value: object, variables: Mapping[str, Any]) -> Rendered:
        """Render ``value``, templating every string inside it.

        A template that gives one value returns that value: ``{{ expression }}``, or the one
        expression that a condition leaves. Any other template renders to text. Variables are
        templated when read, so a variable may refer to others.

        Args:
            value: Plain data as loaded from YAML.
            variables: Variables by name, as loaded (not yet templated).

        Returns:
            The rendered value, with ``Unknown`` for any part that could not be known.
        """
        self.env.deadline = time.monotonic() + RENDER_SECONDS
        scope = _Scope(self, variables)
        return _with_text_names(scope.render(value, ()))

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
            raise TemplateBlocked(msg)
        tree = self.env.parse(source)
        _check_tree(tree)
        _guardconcat_checked(tree)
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
        raise TemplateBlocked(msg)
    for loop in tree.find_all(nodes.For):
        if loop.recursive or any(True for _ in loop.find_all(nodes.For)):
            msg = "template blocked: nested or recursive loops not allowed"
            raise TemplateBlocked(msg)


def _guardconcat_checked(tree: nodes.Node) -> None:
    """Send every ``~`` through a size-checked filter; Jinja joins them unchecked."""
    for node in tree.iter_child_nodes():
        _guardconcat_checked(node)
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
        nodes.List(node.nodes, lineno=node.lineno),
        CONCAT_FILTER,
        [],
        [],
        None,
        None,
        lineno=node.lineno,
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
            return value if isinstance(value, TaskResult) else Unknown(value.reasons)
        if isinstance(value, dict):
            return {_name(k): self.render(v, stack) for k, v in value.items()}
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
            self.env.tick()
            template, native = self.templar.compile(source)
            context = template.new_context(self, shared=True)
            if native:
                for _ in template.root_render_func(context):
                    pass
                return _with_newlines(_from_native(context.vars.get(_RESULT)), source)
            found = _from_native(self.env.concat(template.root_render_func(context)))
            return _with_newlines(found, source)
        except UnknownUsed as exc:
            return exc.unknown
        except TemplateBlocked as exc:
            if self.stack and isinstance(exc, RenderTooLarge):
                raise  # or a list that doubles would start again from one unknown value
            return Unknown.of(str(exc))
        except SecurityError as exc:
            return Unknown.of(f"template blocked: {exc}")
        except TemplateSyntaxError as exc:
            return _template_error(exc)
        except TemplateError as exc:
            return _template_error(exc)
        # Boundary: any other failure inside a template becomes an Unknown, not a crash.
        except Exception as exc:  # pylint: disable=broad-exception-caught
            return Unknown.of(f"template error: {type(exc).__name__}")


def _with_newlines(value: Rendered, source: str) -> Rendered:
    """Give text the line ends its template has at the end, which Jinja takes away."""
    if not isinstance(value, str):
        return value
    lost = _line_ends(source) - _line_ends(value)
    return value + "\n" * lost if lost > 0 else value


def _line_ends(text: str) -> int:
    return len(text) - len(text.rstrip("\n"))


def without_omitted(value: Rendered) -> Rendered:
    """Leave out every part that is Ansible's ``omit``, however deep it is."""
    if isinstance(value, dict):
        return {k: without_omitted(v) for k, v in value.items() if v != OMIT}
    if isinstance(value, list):
        return [without_omitted(v) for v in value if v != OMIT]
    return value


def _template_error(exc: TemplateError) -> Unknown:
    match = _MISSING_FILTER.search(str(exc))
    if match:
        return Unknown.of(f"{match.group(1)} not supported: {match.group(2)}")
    if isinstance(exc, TemplateSyntaxError):
        return Unknown.of(f"template syntax error: line {exc.lineno}")
    return Unknown.of(f"template error: {type(exc).__name__}")


def _name(key: object) -> Any:  # noqa: ANN401
    """Return a mapping's key as a template sees it: ``ports[80]`` finds the number 80."""
    return key if isinstance(key, int) else str(key)


def _with_text_names(value: Rendered) -> Rendered:
    """Return a finished value with text as names, as every setting of a resource has."""
    if isinstance(value, dict):
        return {str(k): _with_text_names(v) for k, v in value.items()}
    return [_with_text_names(v) for v in value] if isinstance(value, list) else value


def _plain(value: object) -> Rendered:
    if value is None or isinstance(value, bool | int | str):
        return value
    if isinstance(value, float):
        return value if math.isfinite(value) else Unknown.of("number is not finite")
    return str(value)


def _from_native(value: object, depth: int = 0, seen: Iterator[int] | None = None) -> Rendered:
    """Return a template's result as plain data; ``seen`` counts everything in it."""
    seen = itertools.count(1) if seen is None else seen
    if next(seen) > MAX_VALUES:
        msg = f"template blocked: more than {MAX_VALUES} values in lists and mappings"
        raise RenderTooLarge(msg)
    if isinstance(value, UnknownValue):
        return value.unknown
    if isinstance(value, Undefined):
        try:
            # Jinja has no public way to raise an undefined's own error.
            value._fail_with_undefined_error()  # pylint: disable=protected-access
        except UnknownUsed as exc:
            return exc.unknown
    if depth > 100:
        return Unknown.of("template result nested too deeply")
    if isinstance(value, str):
        limit_size(len(value))
        return str(value)
    if value is None or isinstance(value, bool | int | float):
        return _plain(value)
    if isinstance(value, Mapping):
        return {_name(k): _from_native(v, depth + 1, seen) for k, v in value.items()}
    if isinstance(value, list | tuple | range) or _is_iterator(value):
        items: list[Rendered] = []
        for item in cast(Iterable[object], value):
            items.append(_from_native(item, depth + 1, seen))
            limit_size(len(items))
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


AFTER_APPLY: Final = "known after apply: "


def strip_unknown(value: Rendered) -> JSONValue:
    """Replace every ``Unknown`` inside ``value`` with ``None``.

    A value that comes from one resource created earlier becomes ``${address.id}``, the way the
    Terraform parser writes a reference, so what it points at can still be followed.
    """
    if isinstance(value, Unknown):
        reasons = sorted(value.reasons)
        if len(reasons) == 1 and reasons[0].startswith(AFTER_APPLY):
            return f"${{{reasons[0].removeprefix(AFTER_APPLY)}.id}}"
        return None
    if isinstance(value, dict):
        return {k: strip_unknown(v) for k, v in value.items()}
    if isinstance(value, list):
        return [strip_unknown(v) for v in value]
    return value
