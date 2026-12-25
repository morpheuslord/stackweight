"""Asking the questions of ``stackweight define`` and showing what the answers come to."""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from typing import Final, Protocol

import typer

from stackweight.define.model import NOTHING, AnswerError, Question, check_answer
from stackweight.define.parts import Parts
from stackweight.define.phrases import doing
from stackweight.history.capacity import evaluation_capacity
from stackweight.history.flow import FlowHop, flow
from stackweight.history.words import join, number
from stackweight.load.definitions import CompiledDefinitions
from stackweight.models.parsed_stack import ParsedStack
from stackweight.scenario.evaluator import Evaluation
from stackweight.scenario.model import Scenario

__all__ = [
    "Asks",
    "Unanswered",
    "ask_all",
    "check_given",
    "goes_on",
    "limits_line",
    "questions_json",
]

_MOST_TRIES: Final = 5
_NOT_KNOWN: Final = "leave open"


class Asks(Protocol):
    """Something with questions that depend on what was answered so far."""

    def questions(self, answers: Mapping[str, str], /) -> list[Question]:
        """Return every question that applies."""
        ...


class Unanswered(Exception):
    """Questions are left and nobody is there to ask. Holds them."""

    def __init__(self, questions: Sequence[Question]) -> None:
        """Keep the questions."""
        super().__init__(", ".join(q.key for q in questions))
        self.questions = tuple(questions)


def check_given(plan: Asks, given: Mapping[str, str]) -> dict[str, str]:
    """Check answers given as ``--set key=value`` and return them as they are kept.

    Raises:
        AnswerError: A key names no question, or a value does not fit it.
    """
    kept: dict[str, str] = {}
    waiting = dict(given)
    while waiting:
        questions = {q.key: q for q in plan.questions(kept)}
        found = [key for key in waiting if key in questions]
        if not found:
            known = ", ".join(questions) or "none, because nothing is left to fill in"
            msg = f"no question has the key {min(waiting)}; the keys are: {known}"
            raise AnswerError(msg)
        for key in found:
            question = questions[key]
            try:
                kept[key] = check_answer(question, waiting.pop(key))
            except AnswerError as exc:
                msg = f"{key}: {exc}"
                raise AnswerError(msg) from None
    return kept


def _put(question: Question) -> str:
    """Print a question and return what is shown in front of the answer."""
    if question.kind == "choice":
        typer.echo(question.ask)
        for i, choice in enumerate(question.choices, 1):
            typer.echo(f"  {i}  {choice.say}")
        values = [c.value for c in question.choices]
        first = question.suggestion
        return f"[{values.index(first) + 1 if first in values else 1}] "
    shown = question.suggestion if question.suggestion is not None else _NOT_KNOWN
    if question.kind == "several":
        typer.echo(f"{question.ask} One or more:")
        for i, choice in enumerate(question.choices, 1):
            typer.echo(f"  {i}  {choice.say}")
        values = [c.value for c in question.choices]
        marked = [str(values.index(v.strip()) + 1) for v in shown.split(",") if v.strip() in values]
        return f"[{', '.join(marked) or NOTHING}] "
    typer.echo(f"{question.ask} [{shown}]")
    return "  "


def _ask(question: Question, read: Callable[[str], str]) -> str:
    front = _put(question)
    for _ in range(_MOST_TRIES):
        text = read(front).strip()
        if text == "?":
            typer.echo(f"  {question.why}")
            continue
        try:
            return check_answer(question, text)
        except AnswerError as exc:
            typer.echo(f"  {exc}")
    msg = f"no answer to {question.key} could be used"
    raise AnswerError(msg)


def ask_all(
    plan: Asks,
    given: Mapping[str, str],
    *,
    read: Callable[[str], str] | None,
    suggestions: bool = False,
) -> dict[str, str]:
    """Ask what is left, one question at a time, and return every answer.

    Args:
        plan: What to ask.
        given: Answers that are already there, as :func:`check_given` returns them.
        read: Reads a line after showing a text; ``None`` when nobody can answer.
        suggestions: Take the suggestion for everything that is left.

    Raises:
        Unanswered: Something is left, nobody can answer and suggestions are not wanted.
        AnswerError: An answer could not be used several times in a row.
    """
    answers = dict(given)
    while True:
        left = [q for q in plan.questions(answers) if q.key not in answers]
        if not left:
            return answers
        question = left[0]
        if suggestions:
            answers |= {q.key: q.suggestion or "" for q in left}
        elif question.settled:
            answers[question.key] = question.suggestion or ""
            if read is not None:
                typer.echo(f"{question.ask}\n  {question.say(answers[question.key])}")
        elif read is None:
            raise Unanswered([q for q in left if not q.settled and not q.optional] or [question])
        else:
            answers[question.key] = _ask(question, read)


def questions_json(questions: Sequence[Question]) -> str:
    """Return questions for a script: their keys, suggestions and choices."""
    data = [
        {
            "key": q.key,
            "ask": q.ask,
            "why": q.why,
            "kind": q.kind,
            "suggestion": q.suggestion,
            "choices": [{"value": c.value, "say": c.say} for c in q.choices],
            "answered_by_the_code": q.settled,
            "optional": q.optional,
        }
        for q in questions
    ]
    return json.dumps(data, indent=2, ensure_ascii=False)


def _often(per_s: float) -> str:
    """Return a rate in the unit that gives a figure a person can picture."""
    for times, unit in ((1, "s"), (3600, "hour"), (86400, "day")):
        if per_s * times >= (0.05 if unit == "s" else 1):
            break
    return f"{number(per_s * times)} /{unit}"


def _rows(hops: Sequence[FlowHop]) -> list[tuple[str, str, str, str]]:
    """Return a row for each resource: its busiest hop, in the order the work reaches it."""
    busiest: dict[str, FlowHop] = {}
    for hop in hops:
        if hop.address is None:
            continue
        old = busiest.get(hop.label)
        if old is None or hop.per_s > old.per_s:
            busiest[hop.label] = hop if old is None else hop.model_copy(update={"id": old.id})
    return [
        (
            h.label,
            h.deployment or "",
            _often(h.per_s),
            "-" if h.used is None else f"{h.used:.0%}",
        )
        for h in busiest.values()
    ]


def goes_on(
    parts: Parts,
    stack: ParsedStack,
    evaluation: Evaluation,
    definitions: CompiledDefinitions,
    scenario: Scenario,
    action: str,
) -> list[str]:
    """Return the lines that follow one action through the system."""
    found = flow(
        evaluation,
        action,
        stack=stack,
        definitions=definitions,
        inputs=scenario.load_inputs,
    )
    capacity = evaluation_capacity(evaluation, definitions, scenario, stack)
    people = f", for {capacity.users:,.0f} users" if capacity and capacity.users else ""
    rows = _rows(found.hops)
    if not rows:
        return []
    several = len(stack.deployments) > 1
    widths = [max(len(r[i]) for r in rows) for i in range(4)]
    lines = [f"{doing(action, parts.names)} now goes on like this{people}:"]
    for label, deployment, per_s, used in rows:
        cells = [f"  {label:<{widths[0]}}"]
        if several:
            cells.append(f"{deployment:<{widths[1]}}")
        cells += [f"{per_s:>{widths[2]}}", f"{used:>{widths[3] + 2}}"]
        lines.append("   ".join(cells).rstrip())
    return lines


def limits_line(
    stack: ParsedStack,
    evaluation: Evaluation,
    definitions: CompiledDefinitions,
    scenario: Scenario,
) -> str:
    """Return whether anything is over its limit at the busiest time."""
    capacity = evaluation_capacity(evaluation, definitions, scenario, stack)
    if capacity is None or evaluation.load is None or not evaluation.load.limits:
        return "No limit could be compared with this load."
    over = {limit.label: limit.used for limit in capacity.limits if limit.used > 1}
    if not over:
        return "Nothing is over its limit."
    named = [f"{label} ({used:.0%})" for label, used in list(over.items())[:4]]
    more = f" and {len(over) - 4} more" if len(over) > 4 else ""
    return f"Over {'its limit' if len(over) == 1 else 'their limits'}: {join(named)}{more}."
