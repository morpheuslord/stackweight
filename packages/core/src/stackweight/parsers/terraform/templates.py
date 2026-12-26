"""Render template nodes (quoted strings with interpolations and directives) to text."""

from __future__ import annotations

from collections.abc import Callable

from stackweight.models.values import Unknown, first_unknown
from stackweight.parsers.terraform.access import iteration_pairs
from stackweight.parsers.terraform.hclvalues import (
    HclValue,
    checked_text,
    find_unknown,
    to_bool,
    to_string,
)
from stackweight.parsers.terraform.scope import Scope
from stackweight.parsers.terraform.syntax import Node, Template, TemplateFor, TemplateIf

type NodeEvaluator = Callable[[Node, Scope], HclValue]


def single_interpolation(template: Template) -> Node | None:
    """Return the expression of a template that is exactly one ``${...}``, else ``None``.

    Terraform returns such a template's value without converting it to a string.
    """
    if len(template.parts) == 1:
        part = template.parts[0]
        if not isinstance(part, str | TemplateIf | TemplateFor):
            return part
    return None


def render(template: Template, evaluate: NodeEvaluator, scope: Scope) -> str | Unknown:
    """Render ``template`` to a string; any unknown part makes the whole result unknown.

    When every unknown part is a reference, the result keeps the text with the references in
    their places.

    Raises:
        EvalError: when an interpolated value cannot be converted to a string.
    """
    return _joined([_render_part(part, evaluate, scope) for part in template.parts])


def _joined(pieces: list[str | Unknown]) -> str | Unknown:
    unknown = first_unknown(*pieces)
    checked_text(sum(len(p) for p in pieces if isinstance(p, str)))
    if unknown is None:
        return "".join(p for p in pieces if isinstance(p, str))
    texts = [p.text if isinstance(p, Unknown) else p for p in pieces]
    known = [t for t in texts if t is not None]
    return Unknown(unknown.reasons, "".join(known) if len(known) == len(texts) else None)


def _render_part(part: str | Node, evaluate: NodeEvaluator, scope: Scope) -> str | Unknown:
    if isinstance(part, str):
        return part
    if isinstance(part, TemplateIf):
        flag = evaluate(part.cond, scope)
        if isinstance(flag, Unknown):
            return flag
        return render(part.then if to_bool(flag) else part.other, evaluate, scope)
    if isinstance(part, TemplateFor):
        return _render_for(part, evaluate, scope)
    value = evaluate(part, scope)
    unknown = find_unknown(value)
    if unknown is not None:
        return unknown
    return to_string(value)


def _render_for(part: TemplateFor, evaluate: NodeEvaluator, scope: Scope) -> str | Unknown:
    pairs = iteration_pairs(evaluate(part.collection, scope))
    if isinstance(pairs, Unknown):
        return pairs
    out: list[str | Unknown] = []
    for key, item in pairs:
        names: dict[str, HclValue] = {part.value_var: item}
        if part.key_var:
            names[part.key_var] = key
        out.append(render(part.body, evaluate, scope.with_names(names)))
    return _joined(out)
