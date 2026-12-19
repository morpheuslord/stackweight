"""Price filter values: wildcards and ``${...}`` templates.

A filter value in a cost model is one of:

- an exact value: ``"NAT Gateway"``;
- a value with ``*`` at the start, the end or both, matching an ending, a beginning or a part
  of the price-list attribute: ``"*-NatGateway-Hours"`` matches AWS usage types, which carry
  a region prefix such as ``EU-``; ``*`` anywhere else is an error;
- either of the above holding ``${<CEL>}`` templates, filled from the component's activation
  before matching: ``"${attrs.instance_type}"``.

Text inside a template is CEL, so it may hold ``*`` (multiplication) freely.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from functools import lru_cache
from typing import Any, Final

from stackweight.expr import Expression, ExpressionError, compile_expression
from stackweight.models.values import Unknown

_TEMPLATE: Final = re.compile(r"\$\{([^{}]*)\}")
WILDCARD: Final = "*"


@lru_cache(maxsize=4096)
def cached_expression(source: str) -> Expression:
    """Compile ``source`` with the default limits, reusing earlier compilations.

    Raises:
        ExpressionError: When the source does not compile.
    """
    return compile_expression(source)


def template_sources(value: str) -> list[str]:
    """Return the CEL source of every ``${...}`` template in ``value``."""
    return [m.group(1).strip() for m in _TEMPLATE.finditer(value)]


def filter_problem(value: str) -> str | None:
    """Return what is wrong with a filter value's syntax, or ``None`` when it is valid."""
    if not value:
        return "filter value is empty"
    outside = _TEMPLATE.sub("", value)
    if "${" in outside or "}" in outside:
        return f"filter value {value!r} has an unclosed or nested ${{...}} template"
    for source in template_sources(value):
        if not source:
            return f"filter value {value!r} has an empty ${{}} template"
    inner = outside.strip(WILDCARD)
    if WILDCARD in inner:
        return f"filter value {value!r} has '*' other than at the start or end"
    if value.strip(WILDCARD) == "":
        return f"filter value {value!r} matches everything; leave the filter out instead"
    return None


def render_value(value: str, activation: Mapping[str, Any]) -> str | Unknown:
    """Fill the templates in one filter value.

    Args:
        value: The filter value.
        activation: The component's activation.

    Returns:
        The filled value, or the merge of the unknowns the templates read.

    Raises:
        ExpressionError: When a template fails or does not give a string or whole number.
    """
    unknown: Unknown | None = None
    parts: list[str] = []
    last = 0
    for match in _TEMPLATE.finditer(value):
        parts.append(value[last : match.start()])
        last = match.end()
        source = match.group(1).strip()
        result = cached_expression(source).evaluate(activation)
        if isinstance(result, Unknown):
            unknown = result if unknown is None else unknown.merge(result)
            continue
        parts.append(_as_text(source, result))
    parts.append(value[last:])
    return unknown if unknown is not None else "".join(parts)


def render_filters(
    filters: Mapping[str, str], activation: Mapping[str, Any]
) -> dict[str, str] | Unknown:
    """Fill the templates in every filter value; see :func:`render_value`."""
    out: dict[str, str] = {}
    unknown: Unknown | None = None
    for key, value in filters.items():
        rendered = render_value(value, activation)
        if isinstance(rendered, Unknown):
            unknown = rendered if unknown is None else unknown.merge(rendered)
        else:
            out[key] = rendered
    return unknown if unknown is not None else out


def matches(pattern: str, actual: str) -> bool:
    """Whether a filled filter value matches a price-list attribute value.

    ``*`` at the start or end of ``pattern`` matches any text there; comparison is exact
    otherwise.
    """
    starts = pattern.startswith(WILDCARD)
    ends = pattern.endswith(WILDCARD) and len(pattern) > 1
    core = pattern[1 if starts else 0 : -1 if ends else None]
    if starts and ends:
        return core in actual
    if starts:
        return actual.endswith(core)
    if ends:
        return actual.startswith(core)
    return actual == pattern


def _as_text(source: str, result: object) -> str:
    if isinstance(result, str):
        return result
    if isinstance(result, bool):
        return "true" if result else "false"
    if isinstance(result, int):
        return str(result)
    if isinstance(result, float) and result.is_integer():
        return str(int(result))
    raise ExpressionError(
        source, f"a filter template must give text or a whole number, got {result!r}"
    )
