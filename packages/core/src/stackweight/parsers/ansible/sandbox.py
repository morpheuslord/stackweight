"""The Jinja sandbox Ansible templates run in, with Stackweight's extra limits.

See :mod:`.templating` for what the limits are and why. Everything here raises
:class:`UnknownUsed` or :class:`TemplateBlocked` to end a render; the templar turns those into
``Unknown`` values.
"""

from __future__ import annotations

import math
import time
from collections.abc import Callable, Generator, Iterable, Iterator, Mapping
from dataclasses import dataclass, field
from functools import wraps
from itertools import islice
from typing import Any, NoReturn

from jinja2.exceptions import SecurityError
from jinja2.nativetypes import NativeCodeGenerator
from jinja2.runtime import StrictUndefined, Undefined
from jinja2.sandbox import ImmutableSandboxedEnvironment
from jinja2.utils import missing

from stackweight.models.values import Unknown
from stackweight.parsers.ansible.filters import (
    ANSIBLE_FILTERS,
    HOLDING_FILTERS,
    JINJA_FILTERS,
    LAZY_FILTERS,
    WIDE_FORMAT,
    FilterBlocked,
    checked_join,
    checked_replace,
)
from stackweight.parsers.ansible.jinja_tests import ANSIBLE_TESTS, RESULT_TESTS

OMIT = "__stackweight_omit_placeholder__"
"""The value of Ansible's ``omit``; arguments equal to it are dropped by the caller."""

MAX_RENDER_CHARS = 1_048_576
"""Longest text or list a template may produce."""

MAX_RANGE = 10_000
"""Longest ``range()`` a template may build."""

CONCAT_FILTER = "__stackweight_concat"
_STR_METHODS = frozenset(
    {
        "capitalize", "count", "endswith", "find", "format", "index", "isalnum", "isalpha",
        "isdigit", "islower", "isspace", "isupper", "join", "lower", "lstrip", "partition",
        "replace", "rfind", "rpartition", "rsplit", "rstrip", "split", "splitlines",
        "startswith", "strip", "title", "upper",
    }
)  # fmt: skip


class UnknownUsed(Exception):
    """A render used a value that cannot be known; carries the reasons."""

    def __init__(self, unknown: Unknown) -> None:
        """Carry ``unknown``."""
        super().__init__(unknown.reason_text())
        self.unknown = unknown


class TemplateBlocked(Exception):
    """A render broke a sandbox limit; the message starts ``template blocked``."""


class RenderTooLarge(TemplateBlocked):
    """A render took all of its time or room: what it was read for ends with it."""


class MissingValue(StrictUndefined):
    """An undefined name: ``default`` replaces it, any other use makes the value unknown."""

    def _fail_with_undefined_error(self, *_args: Any, **_kwargs: Any) -> NoReturn:  # noqa: ANN401
        if self._undefined_exception is SecurityError:
            raise TemplateBlocked(f"template blocked: {self._undefined_hint}")
        name = str(self._undefined_name)
        if self._undefined_obj is not missing:
            raise UnknownUsed(Unknown.of(f"undefined attribute: {name}"))
        if name.startswith("ansible_") or name in ("hostvars", "groups"):
            raise UnknownUsed(Unknown.of(f"runtime fact not available: {name}"))
        raise UnknownUsed(Unknown.of(f"undefined variable: {name}"))

    def __getattr__(self, name: str) -> Any:  # noqa: ANN401
        """Return the same undefined value, so ``a.b.c | default(x)`` works."""
        if name.startswith("__"):
            raise AttributeError(name)
        return self

    def __getitem__(self, _key: object) -> Any:  # noqa: ANN401
        """Return the same undefined value for any item."""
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


@dataclass(frozen=True, slots=True)
class TaskResult(Unknown):
    """The registered result of a task: unknown until it runs, but for a few ``known`` parts.

    ``known`` holds the loop's item, and ``skipped`` for a task that does not run. Nothing else
    says ``skipped``, so asking whether it is defined has an answer.
    """

    known: Mapping[str, Any] = field(default_factory=dict, compare=False)


class UnknownValue:
    """A defined value that cannot be known; any use makes the rendered value unknown."""

    __slots__ = ("known", "unknown")

    def __init__(self, unknown: Unknown) -> None:
        """Wrap ``unknown``."""
        self.unknown = unknown
        self.known = unknown.known if isinstance(unknown, TaskResult) else {}

    def _part(self, key: object) -> Any:  # noqa: ANN401
        if key in self.known:
            return to_jinja(self.known[str(key)])
        if key == "skipped" and isinstance(self.unknown, TaskResult):
            return MissingValue(name="skipped", obj=self)
        return UnknownValue(Unknown(self.unknown.reasons)) if self.known else self

    def _fail(self, *_args: object, **_kwargs: object) -> NoReturn:
        raise UnknownUsed(self.unknown)

    def __getattr__(self, name: str) -> Any:  # noqa: ANN401
        """Return the same unknown for any attribute, so chains stay unknown."""
        if name.startswith("__"):
            raise AttributeError(name)
        return self._part(name)

    def __getitem__(self, key: object) -> Any:  # noqa: ANN401
        """Return the same unknown for any item, so chains stay unknown."""
        return self._part(key)

    __str__ = __iter__ = __len__ = __bool__ = __int__ = __float__ = _fail
    __eq__ = __ne__ = __lt__ = __le__ = __gt__ = __ge__ = __contains__ = _fail
    __add__ = __radd__ = __sub__ = __rsub__ = __mul__ = __rmul__ = _fail
    __truediv__ = __rtruediv__ = __floordiv__ = __mod__ = __rmod__ = __pow__ = _fail
    __neg__ = __pos__ = __call__ = __format__ = _fail
    __hash__ = None  # type: ignore[assignment]


def _skipped(value: object) -> bool:
    """Whether a registered result is of a task that does not run."""
    if isinstance(value, UnknownValue) and isinstance(value.unknown, TaskResult):
        return bool(value.known.get("skipped"))
    raise_if_unknown(value)
    return isinstance(value, Mapping) and bool(value.get("skipped"))


def _changed(value: object) -> bool:
    """Whether a registered result changed something, which is known of a skipped task only."""
    if isinstance(value, UnknownValue) and value.known.get("skipped"):
        return False
    raise_if_unknown(value)
    if isinstance(value, Mapping) and "changed" in value:
        return bool(value["changed"])
    raise UnknownUsed(Unknown.of("known when the task runs: changed"))


def _result_test(says: bool) -> Callable[[object], bool]:
    """A test of a registered result, whose task is taken to have gone well."""

    def test(value: object) -> bool:
        if isinstance(value, Undefined):
            raise_if_unknown(value)
        return says

    return test


def _lookup(*args: object, **_kwargs: object) -> UnknownValue:
    name = args[0] if args else "?"
    return UnknownValue(Unknown.of(f"lookup not evaluated: {name}"))


class _ValueGenerator(NativeCodeGenerator):
    """Generates templates that give their constants as they are: ``{{ [1, 2] }}`` is a list."""

    @staticmethod
    def _output_const_repr(group: Iterable[Any]) -> str:
        held = [value for value in group if value is not None]
        return repr(held[0] if len(held) == 1 else "".join(map(str, held)))


class SandboxEnvironment(ImmutableSandboxedEnvironment):
    """Jinja's immutable sandbox with Stackweight's limits and filter set."""

    # Templates give values, not only text: a list between ``{% if %}`` and ``{% endif %}``.
    code_generator_class = _ValueGenerator
    intercepted_binops = frozenset({"*", "**", "+", "%"})

    def __init__(self) -> None:
        """Set up the globals and the filter allowlist."""
        # The optimiser folds constants at compile time, outside the limits below; keep it off.
        super().__init__(
            undefined=MissingValue, autoescape=False, trim_blocks=True, optimized=False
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
        kept[CONCAT_FILTER] = concat_checked
        guarded = {name: self.guard(name, f) for name, f in {**kept, **ANSIBLE_FILTERS}.items()}
        self.filters.clear()
        self.filters.update(guarded)
        self.tests.update({name: self.guard(name, f) for name, f in ANSIBLE_TESTS.items()})
        self.tests.update({name: _result_test(says) for name, says in RESULT_TESTS.items()})
        self.tests.update(dict.fromkeys(("skipped", "skip"), _skipped))
        self.tests.update(dict.fromkeys(("changed", "change"), _changed))
        for named in (self.filters, self.tests):
            named.update({f"ansible.builtin.{k}": v for k, v in named.items()})

    def concat(self, nodes: Iterable[Any]) -> Any:  # noqa: ANN401
        """Join what a template gave as Ansible does: one value as itself, several as text."""
        found: list[Any] = []
        size = 0
        for node in nodes:
            self.tick()
            if node is None:
                continue
            found.append(node)
            size += len(node) if isinstance(node, str) else 1
            limit_size(size)
        return found[0] if len(found) == 1 else concat_checked(found)

    def tick(self) -> None:
        """End the render when its time budget is spent."""
        if time.monotonic() > self.deadline:
            msg = "template blocked: render took longer than the time budget"
            raise RenderTooLarge(msg)

    def _range(self, *args: int) -> range:
        self.tick()
        result = range(*args)
        if len(result) > MAX_RANGE:
            msg = f"template blocked: range longer than {MAX_RANGE}"
            raise TemplateBlocked(msg)
        return result

    def guard(self, name: str, func: Callable[..., Any]) -> Callable[..., Any]:
        """Wrap a filter with the time check, unknown checks and size limits."""
        lazy = name in LAZY_FILTERS
        holds = name in HOLDING_FILTERS

        @wraps(func)
        def guarded(*args: Any, **kwargs: Any) -> Any:  # noqa: ANN401
            self.tick()
            if not lazy:
                for arg in (*args, *kwargs.values()):
                    if not holds or not isinstance(arg, Mapping | list | tuple):
                        raise_if_unknown(arg)
            try:
                result = func(*args, **kwargs)
                if isinstance(result, Generator):
                    result = list(islice(result, MAX_RENDER_CHARS + 1))
                    limit_size(len(result))
                return to_jinja(result)
            except FilterBlocked as exc:
                raise TemplateBlocked(f"template blocked: {name}: {exc}") from None

        return guarded  # wraps() keeps Jinja's pass_context and pass_environment marks

    def call_binop(self, context: Any, operator: str, left: Any, right: Any) -> Any:  # noqa: ANN401
        """Check sizes and unknowns before an intercepted operator runs."""
        self.tick()
        if not (operator == "+" and isinstance(left, list) and isinstance(right, list)):
            raise_if_unknown([left, right])
        if operator == "*":
            sized = left if isinstance(left, str | list) else right
            times = right if sized is left else left
            if isinstance(sized, str | list) and isinstance(times, int):
                limit_size(len(sized) * times)
        elif operator == "**" and isinstance(right, int | float) and abs(right) > 1024:
            msg = "template blocked: exponent too large"
            raise TemplateBlocked(msg)
        elif operator == "+" and isinstance(left, str | list) and isinstance(right, str | list):
            limit_size(len(left) + len(right))
        elif operator == "%" and isinstance(left, str) and WIDE_FORMAT.search(left):
            msg = "template blocked: format width too large"
            raise TemplateBlocked(msg)
        return super().call_binop(context, operator, left, right)

    def getattr(self, obj: Any, attribute: str) -> Any:  # noqa: ANN401
        """Read an attribute inside the time budget."""
        self.tick()
        return super().getattr(obj, attribute)

    def getitem(self, obj: Any, argument: Any) -> Any:  # noqa: ANN401
        """Read an item inside the time budget."""
        self.tick()
        return super().getitem(obj, argument)

    # Jinja spells these positional-only through dunder names (__self, __context, __obj); this
    # uses the real positional-only marker, which pylint reads as a different signature.
    def call(  # pylint: disable=arguments-differ
        self,
        context: Any,  # noqa: ANN401
        obj: Any,  # noqa: ANN401
        /,
        *args: Any,  # noqa: ANN401
        **kwargs: Any,  # noqa: ANN401
    ) -> Any:  # noqa: ANN401
        """Call a function, allowing only safe string methods and small numbers.

        ``context`` and ``obj`` are positional-only, as in Jinja, so a template can still pass
        keyword arguments with those names to the function it calls.
        """
        self.tick()
        owner = getattr(obj, "__self__", None)
        if isinstance(owner, str | bytes) and getattr(obj, "__name__", "") not in _STR_METHODS:
            msg = f"template blocked: str.{getattr(obj, '__name__', '?')} not allowed"
            raise TemplateBlocked(msg)
        # Jinja hands a function in a loop or a block the variables of it, which are no arguments.
        given = {k: v for k, v in kwargs.items() if k not in ("_loop_vars", "_block_vars")}
        for arg in (*args, *given.values()):
            if obj is not dict or not isinstance(arg, list):
                raise_if_unknown(arg)
            if isinstance(owner, str) and isinstance(arg, int) and abs(arg) > MAX_RENDER_CHARS:
                msg = "template blocked: number argument too large"
                raise TemplateBlocked(msg)
        try:
            if isinstance(owner, str) and obj.__name__ == "replace":
                return checked_replace(owner, *args, **given)
            if isinstance(owner, str) and obj.__name__ == "join":
                return checked_join(args[0] if args else (), owner)
        except FilterBlocked as exc:
            raise TemplateBlocked(f"template blocked: str.{obj.__name__}: {exc}") from None
        result = super().call(context, obj, *args, **kwargs)
        if isinstance(result, str | list):
            limit_size(len(result))
        return result

    def wrap_str_format(self, value: Any) -> Callable[..., str] | None:  # noqa: ANN401
        """Refuse ``str.format`` with a field width large enough to exhaust memory."""
        wrapped = super().wrap_str_format(value)
        if wrapped is None:
            return None
        if WIDE_FORMAT.search(str(value.__self__)):
            msg = "template blocked: format width too large"
            raise TemplateBlocked(msg)
        return wrapped

    def unsafe_undefined(self, obj: Any, attribute: str) -> Undefined:  # noqa: ANN401
        """End the render when the sandbox refuses an attribute."""
        msg = f"template blocked: unsafe attribute {attribute} of {type(obj).__name__}"
        raise TemplateBlocked(msg)


def concat_checked(parts: list[Any]) -> str:
    """Join the parts of a text or a ``~`` expression, refusing results over the size limit."""
    raise_if_unknown(parts)
    texts: list[str] = []
    size = 0
    for part in parts:
        text = str(part)
        size += len(text)
        limit_size(size)
        texts.append(text)
    return "".join(texts)


def limit_size(size: int) -> None:
    """End the render when a value would be larger than :data:`MAX_RENDER_CHARS`."""
    if size > MAX_RENDER_CHARS:
        msg = f"template blocked: value larger than {MAX_RENDER_CHARS}"
        raise TemplateBlocked(msg)


def raise_if_unknown(value: object) -> None:
    """End the render when ``value`` holds unknown or undefined parts, with all their reasons."""
    found: Unknown | None = None
    for unknown in _unknown_parts(value, 0):
        found = unknown if found is None else found.merge(unknown)
    if found is not None:
        raise UnknownUsed(found)


def _unknown_parts(value: object, depth: int) -> Iterator[Unknown]:
    if isinstance(value, UnknownValue):
        yield Unknown(value.unknown.reasons)
    elif isinstance(value, Undefined):
        try:
            # Jinja has no public way to raise an undefined's own error.
            value._fail_with_undefined_error()  # pylint: disable=protected-access
        except UnknownUsed as exc:
            yield exc.unknown
    elif depth <= 20 and isinstance(value, dict | list | tuple):
        for item in value.values() if isinstance(value, dict) else value:
            yield from _unknown_parts(item, depth + 1)


def to_jinja(value: object) -> Any:  # noqa: ANN401
    """Turn a rendered value into what templates see: ``Unknown`` becomes an unknown proxy."""
    if isinstance(value, Unknown):
        return UnknownValue(value)
    if isinstance(value, dict):
        return {k: to_jinja(v) for k, v in value.items()}
    if isinstance(value, list):
        return [to_jinja(v) for v in value]
    return value
