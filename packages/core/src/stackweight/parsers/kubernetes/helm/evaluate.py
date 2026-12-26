"""Walk parsed templates and write their text. Nothing here runs code from a chart.

The walk is bounded: a chart gets a fixed number of steps, a depth for templates that include
each other, and a size for what it writes. A hostile chart ends with a
:class:`~.errors.TemplateError` that names the template and line, as a wrong one does.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from typing import Any, Final

from stackweight.parsers.kubernetes.helm.errors import TemplateError
from stackweight.parsers.kubernetes.helm.functions import FUNCTIONS
from stackweight.parsers.kubernetes.helm.regex import price
from stackweight.parsers.kubernetes.helm.syntax import (
    Action,
    Call,
    Chain,
    Define,
    Field,
    Function,
    If,
    Jump,
    Literal,
    Node,
    Pipeline,
    Range,
    Template,
    Term,
    Text,
    Variable,
    With,
    parse_template,
)
from stackweight.parsers.kubernetes.helm.values import (
    MAX_LENGTH,
    Methods,
    bounded,
    is_empty,
    shown,
)

__all__ = ["UNSET", "Engine"]

_MAX_STEPS: Final = 4_000_000
_MAX_DEPTH: Final = 70
_NOTHING: Final = object()
_MISSING: Final = "<no value>"
"""What Go writes for nothing. Helm takes it out of a finished page, so a named template that
writes a missing value is not empty to the one that includes it."""
UNSET: Final = "unset"
"""What a required value that nobody gave is written as."""


class _Break(Exception):
    """``break``."""


class _Continue(Exception):
    """``continue``."""


class _Scope:
    """Where a template is: its data, its variables, and its name for messages."""

    __slots__ = ("name", "root", "variables")

    def __init__(self, name: str, root: object) -> None:
        self.name = name
        self.root = root
        self.variables: list[tuple[str, Any]] = [("$", root)]

    def get(self, name: str) -> object:
        for known, value in reversed(self.variables):
            if known == name:
                return value
        message = f"the variable {name} is not set"
        raise TemplateError(message)

    def set(self, name: str, value: object) -> None:
        for index in range(len(self.variables) - 1, -1, -1):
            if self.variables[index][0] == name:
                self.variables[index] = (name, value)
                return
        message = f"the variable {name} is not set"
        raise TemplateError(message)


class Engine:
    """Renders the templates of one chart and its subcharts.

    Args:
        warn: Called with a message, template and line for each value that is missing where
            the chart needs one.
    """

    def __init__(self, warn: Callable[[str, str, int], None]) -> None:
        """Start without templates."""
        self.named: dict[str, tuple[str, tuple[Node, ...]]] = {}
        self._warn = warn
        self._warned: set[tuple[str, int, str]] = set()
        self._steps = _MAX_STEPS
        self._written = 0
        self._depth = 0
        self._own: dict[str, Callable[..., object]] = {
            "include": self._include,
            "tpl": self._tpl,
            "lookup": lambda *_: {},
        }

    def add(self, name: str, text: str, called: str) -> Define:
        """Parse a file and keep the templates it names; later files replace earlier ones.

        ``called`` is the name other templates include the whole file by.
        """
        try:
            parsed = parse_template(text)
        except TemplateError as exc:
            raise TemplateError(exc.message, name, exc.line or 1) from None
        self.named[called] = (name, parsed.body)
        for key, body in parsed.named.items():
            self.named[key] = (name, body)
        return parsed

    def render(self, name: str, parsed: Define, data: object) -> str:
        """Return the text of a file's own body.

        Raises:
            TemplateError: The body cannot be evaluated.
        """
        self._depth = 0
        out: list[str] = []
        try:
            self._body(parsed.body, data, _Scope(name, data), out)
        except RecursionError:
            message = "templates include each other too deeply"
            raise TemplateError(message, name, 1) from None
        except (_Break, _Continue):
            message = "break or continue outside a range"
            raise TemplateError(message, name, 1) from None
        return "".join(out).replace(_MISSING, "")

    # Templates by name

    def _named(self, name: object, data: object) -> str:
        found = self.named.get(shown(name))
        if found is None:
            message = f"there is no template named {shown(name)[:80]!r}"
            raise TemplateError(message)
        self._depth += 1
        if self._depth > _MAX_DEPTH:
            message = "templates include each other too deeply"
            raise TemplateError(message)
        out: list[str] = []
        self._body(found[1], data, _Scope(found[0], data), out)
        self._depth -= 1
        return "".join(out)

    def _include(self, name: object, data: object = None) -> str:
        return self._named(name, data)

    def _tpl(self, text: object, data: object) -> str:
        source = shown(text)
        if "{{" not in source:
            return source
        try:
            parsed = parse_template(source)
        except TemplateError as exc:
            raise TemplateError(exc.message, "a text given to tpl", exc.line) from None
        kept = dict(self.named)
        for key, body in parsed.named.items():
            self.named[key] = ("a text given to tpl", body)
        self._depth += 1
        if self._depth > _MAX_DEPTH:
            message = "templates include each other too deeply"
            raise TemplateError(message)
        out: list[str] = []
        self._body(parsed.body, data, _Scope("a text given to tpl", data), out)
        self._depth -= 1
        self.named = kept
        return "".join(out).replace(_MISSING, "")

    # Nodes

    def _step(self) -> None:
        self._steps -= 1
        if self._steps < 0:
            message = "the chart takes too many steps"
            raise TemplateError(message)

    def _write(self, text: str, out: list[str]) -> None:
        self._written += len(text)
        if self._written > 8 * MAX_LENGTH:
            message = "the chart writes too much text"
            raise TemplateError(message)
        out.append(text)

    def _body(self, nodes: tuple[Node, ...], dot: object, scope: _Scope, out: list[str]) -> None:
        for node in nodes:
            self._step()
            if isinstance(node, Text):
                self._write(node.text, out)
            elif isinstance(node, Action):
                value = self._pipeline(node.pipeline, dot, scope)
                if not node.pipeline.names:
                    self._write(_MISSING if value is None else shown(value), out)
            elif isinstance(node, If | With):
                self._choice(node, dot, scope, out)
            elif isinstance(node, Range):
                self._range(node, dot, scope, out)
            elif isinstance(node, Template):
                self._template(node, dot, scope, out)
            elif isinstance(node, Jump):
                raise _Break if node.word == "break" else _Continue

    def _choice(self, node: If | With, dot: object, scope: _Scope, out: list[str]) -> None:
        kept = len(scope.variables)
        value = self._pipeline(node.pipeline, dot, scope)
        if is_empty(value):
            self._body(node.other, dot, scope, out)
        else:
            self._body(node.body, value if isinstance(node, With) else dot, scope, out)
        del scope.variables[kept:]

    def _range(self, node: Range, dot: object, scope: _Scope, out: list[str]) -> None:
        kept = len(scope.variables)
        bare = Pipeline(node.pipeline.calls, node.pipeline.line)
        value = self._pipeline(bare, dot, scope)
        if isinstance(value, Methods):
            value = dict(value.fields)
        pairs: list[tuple[object, object]]
        if isinstance(value, dict):
            pairs = [(k, value[k]) for k in sorted(value)]
        elif isinstance(value, list):
            pairs = list(enumerate(value))
        elif isinstance(value, int) and not isinstance(value, bool):
            if value > self._steps:
                self._steps = 0
                self._step()
            pairs = [(i, i) for i in range(value)]
        elif value is None:
            pairs = []
        else:
            message = f"range over {shown(value)[:40]!r}, which is not a list"
            raise TemplateError(message, scope.name, node.pipeline.line)
        if not pairs:
            self._body(node.other, dot, scope, out)
        names, declares = node.pipeline.names, node.pipeline.declares
        for key, item in pairs:
            self._step()
            values = (key, item) if len(names) == 2 else (item,)
            for name, part in zip(names, values, strict=False):
                if declares:
                    scope.variables.append((name, part))
                else:
                    scope.set(name, part)
            try:
                self._body(node.body, item, scope, out)
            except _Break:
                break
            except _Continue:
                continue
            finally:
                del scope.variables[kept:]
        del scope.variables[kept:]

    def _template(self, node: Template, dot: object, scope: _Scope, out: list[str]) -> None:
        data = self._pipeline(node.pipeline, dot, scope) if node.pipeline is not None else None
        try:
            self._write(self._named(node.name, data), out)
        except TemplateError as exc:
            raise exc.at(scope.name, node.line) from None

    # Pipelines

    def _pipeline(self, pipeline: Pipeline, dot: object, scope: _Scope) -> object:
        value: object = _NOTHING
        try:
            for call in pipeline.calls:
                value = self._call(call, dot, scope, value, pipeline.line)
        except TemplateError as exc:
            raise exc.at(scope.name, pipeline.line) from None
        for name in pipeline.names:
            if pipeline.declares:
                scope.variables.append((name, value))
            else:
                scope.set(name, value)
        return value

    def _call(self, call: Call, dot: object, scope: _Scope, piped: object, line: int) -> object:
        self._step()
        first, *rest = call.terms
        if isinstance(first, Function):
            if first.name in ("and", "or"):
                return self._logic(first.name, rest, dot, scope, piped, line)
            return self._function(first.name, rest, dot, scope, piped, line)
        arguments = [self._term(t, dot, scope, line) for t in rest]
        if piped is not _NOTHING:
            arguments.append(piped)
        if isinstance(first, Field | Variable | Chain):
            return self._fields(first, dot, scope, arguments, line)
        if arguments:
            message = f"{shown(self._term(first, dot, scope, line))[:40]!r} is not a function"
            raise TemplateError(message)
        return self._term(first, dot, scope, line)

    def _logic(
        self,
        name: str,
        terms: list[Term],
        dot: object,
        scope: _Scope,
        piped: object,
        line: int,
    ) -> object:
        """Evaluate ``and`` or ``or``, which stop at the first argument that decides."""
        value: object = None
        for term in terms:
            value = self._term(term, dot, scope, line)
            if is_empty(value) == (name == "and"):
                return value
        return value if piped is _NOTHING else piped

    def _function(
        self,
        name: str,
        terms: list[Term],
        dot: object,
        scope: _Scope,
        piped: object,
        line: int,
    ) -> object:
        plain = name[4:5].lower() + name[5:] if name.startswith("must") and name[4:] else name
        function = self._own.get(name) or FUNCTIONS.get(name) or FUNCTIONS.get(plain)
        if function is None:
            message = f"the function {name} is not known"
            raise TemplateError(message)
        arguments = [self._term(t, dot, scope, line) for t in terms]
        if piped is not _NOTHING:
            arguments.append(piped)
        if plain == "required" and len(arguments) == 2 and arguments[1] in (None, ""):
            self._note(f"a value is required: {shown(arguments[0])}", scope, line)
            return UNSET
        if plain.startswith("regex") and len(arguments) > 1:
            self._steps -= price(arguments[0], shown(arguments[1]))
            self._step()
        return self._apply(function, name, arguments)

    @staticmethod
    def _apply(function: Callable[..., object], name: str, arguments: list[object]) -> object:
        try:
            return bounded(function(*arguments))
        except TypeError:
            message = f"{name} cannot take {len(arguments)} arguments of this kind"
            raise TemplateError(message) from None
        except (ValueError, OverflowError, ArithmeticError, LookupError) as exc:
            message = f"{name} fails: {exc}"
            raise TemplateError(message) from None

    def _term(self, term: Term, dot: object, scope: _Scope, line: int) -> object:
        if isinstance(term, Literal):
            return term.value
        if isinstance(term, Field) and not term.names:
            return dot
        if isinstance(term, Function):
            return self._function(term.name, [], dot, scope, _NOTHING, line)
        if isinstance(term, Pipeline):
            return self._pipeline(term, dot, scope)
        return self._fields(term, dot, scope, [], line)

    def _fields(
        self,
        term: Field | Variable | Chain,
        dot: object,
        scope: _Scope,
        arguments: list[object],
        line: int,
    ) -> object:
        """Read ``.a.b``; the last name may be a function that takes the arguments."""
        if isinstance(term, Field):
            value, shown_as = dot, "."
        elif isinstance(term, Variable):
            value, shown_as = scope.get(term.name), term.name
        else:
            value, shown_as = self._pipeline(term.inner, dot, scope), "the value"
        used = False
        for index, name in enumerate(term.names):
            if isinstance(value, Mapping):
                value = value.get(name)
            elif isinstance(value, Methods):
                function = value.functions.get(name)
                if function is not None:
                    last = index == len(term.names) - 1
                    value = self._apply(function, name, arguments if last else [])
                    used = used or last
                elif name in value.fields:
                    value = value.fields[name]
                else:
                    message = f"there is no .{name} here"
                    raise TemplateError(message)
            else:
                if value is None and index == 0 and isinstance(term, Chain):
                    return None  # brackets are how charts say that a value may be missing
                path = shown_as.rstrip(".") + "." + ".".join(term.names[:index])
                what = "is not set" if value is None else "has no fields"
                self._note(
                    f"{path.rstrip('.')} {what}, but the chart reads .{name} of it", scope, line
                )
                return None
        if arguments and not used:
            message = f".{'.'.join(term.names)} is not a function"
            raise TemplateError(message)
        return value

    def _note(self, message: str, scope: _Scope, line: int) -> None:
        key = (scope.name, line, message)
        if key not in self._warned:
            self._warned.add(key)
            self._warn(message, scope.name, line)
