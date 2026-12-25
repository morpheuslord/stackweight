"""Asking what is left about a system, on a terminal or from what a script gives."""

from __future__ import annotations

import os
import sys
from collections.abc import Sequence
from typing import Final, NamedTuple

import typer

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.catalog.loader import Catalog
from stackweight.cli.define_talk import (
    Asks,
    Unanswered,
    ask_all,
    check_given,
    goes_on,
    limits_line,
    questions_json,
)
from stackweight.cli.evaluate_cmd import read_scenario
from stackweight.cli.stack_inputs import InputFailure
from stackweight.define import AnswerError, CopyPlan, Plan, Written, parts_of, write_load
from stackweight.history.system import SystemSettings, arrange
from stackweight.history.words import join
from stackweight.load.definitions import compile_definitions
from stackweight.load.schema import DefinitionError
from stackweight.models.parsed_stack import ParsedStack
from stackweight.pricing.snapshot_source import SnapshotPriceSource
from stackweight.scenario.evaluator import Evaluator

__all__ = [
    "EXIT_QUESTIONS",
    "LOAD_FILE",
    "Asking",
    "Defined",
    "define",
    "interactive",
    "show_result",
]

EXIT_QUESTIONS: Final = 2
"""Exit code when questions are left and nobody can answer them."""
LOAD_FILE: Final = "load.yaml"


def interactive() -> bool:
    """Whether a person can answer: on a terminal, and never in CI."""
    return sys.stdin.isatty() and not os.environ.get("CI")


class Asking(NamedTuple):
    """How to ask.

    Attributes:
        given: Answers of ``--set``.
        yes: Take the suggestion for the rest.
        edit: Ask for the numbers in the file again as well.
        show: Only print the questions.
        file: What the load file is called in messages.
    """

    given: dict[str, str]
    yes: bool = False
    edit: bool = False
    show: bool = False
    file: str = LOAD_FILE


class Defined(NamedTuple):
    """What was answered: the system as it now is, its settings and its load file."""

    stack: ParsedStack
    settings: SystemSettings
    written: Written
    file: str = LOAD_FILE

    @property
    def new_copies(self) -> list[str]:
        """The deployments that are copies."""
        return [name for name, role in self.settings.roles.items() if role == "copy"]

    @property
    def cluster_flags(self) -> list[str]:
        """What was said about clusters, as ``--cluster`` takes it."""
        out = []
        for root, settings in self.written.clusters.items():
            front = "" if root in ("", ".") else f"{root}:"
            out.append(front + ",".join(f"{k}={v}" for k, v in settings.items()))
        return out


def define(
    stack: ParsedStack, settings: SystemSettings, text: str | None, how: Asking
) -> Defined | None:
    """Ask what is left and return the answers; ``None`` when only the questions were wanted.

    Args:
        stack: The whole system, with ``settings`` in it.
        settings: What was decided about its deployments.
        text: The load file, or ``None`` when there is none.
        how: How to ask.

    Raises:
        InputFailure: The load file has errors.
        AnswerError: An answer cannot be used.
        typer.Exit: Something needs an answer and nobody can give it.
    """
    copies = CopyPlan(stack, settings)
    roles = {q.key for q in copies.questions({})}
    if how.show:
        plan = _plan(stack, text, how)
        typer.echo(questions_json([*copies.questions({}), *plan.questions({})]))
        return None
    given = check_given(copies, {k: v for k, v in how.given.items() if k in roles})
    settings = copies.decide(_ask(copies, given, how))
    stack = arrange(stack, settings) if roles else stack
    plan = _plan(stack, text, how)
    answers = check_given(plan, {k: v for k, v in how.given.items() if k not in roles})
    return Defined(stack, settings, write_load(plan, _ask(plan, answers, how)), how.file)


def _plan(stack: ParsedStack, text: str | None, how: Asking) -> Plan:
    try:
        return Plan(parts_of(stack), text, again=how.edit)
    except DefinitionError as exc:
        for d in exc.diagnostics:
            typer.echo(f"{d.level}: {how.file} {d.path}: {d.message}", err=True)
        msg = f"{how.file} has errors; fix them first"
        raise InputFailure(msg) from None


def _ask(asks: Asks, given: dict[str, str], how: Asking) -> dict[str, str]:
    try:
        return ask_all(asks, given, read=_read if interactive() else None, suggestions=how.yes)
    except Unanswered as exc:
        typer.echo("error: these need an answer, and there is no terminal to ask on:", err=True)
        for question in exc.questions:
            suggested = f" [{question.suggestion}]" if question.suggestion else ""
            typer.echo(f"  {question.key}  {question.ask}{suggested}", err=True)
        typer.echo("Give them with --set KEY=VALUE, or take the suggestions with --yes.", err=True)
        raise typer.Exit(code=EXIT_QUESTIONS) from None


def _read(front: str) -> str:
    try:
        return input(front)
    except EOFError:
        msg = "the answers ended before the questions did; nothing was written"
        raise AnswerError(msg) from None


def _assumed(names: Sequence[str]) -> str:
    """Say which figures nobody gave: how long the new work takes and how much it moves."""
    what = join(names) if len(names) < 4 else f"the {len(names)} new actions"
    return f"The times and sizes of {what} are starting figures. Set your own"


def show_result(done: Defined, following: str) -> None:
    """Print where the new load goes and whether something is over its limit.

    Args:
        done: The system and its load file.
        following: The command that comes next.
    """
    stack, written = done.stack, done.written
    if not written.changed:
        typer.echo("Nothing is left to fill in.")
    definitions = compile_definitions(written.text)
    scenario = read_scenario(None, None)
    catalog = Catalog.load_builtin()
    evaluator = Evaluator(catalog, SnapshotPriceSource.load([]), LibraryBenchmarks.load_builtin())
    evaluation = evaluator.evaluate(
        stack, scenario, definitions, with_sweep=False, with_saturation=False, with_timeline=False
    )
    if written.follow is not None:
        lines = goes_on(
            parts_of(stack, catalog), stack, evaluation, definitions, scenario, written.follow
        )
        typer.echo("\n".join(["", *lines]) if lines else "")
    if written.assumed:
        typer.echo(f"\n{_assumed(written.assumed)}, in {done.file}.")
    for found in evaluation.load.diagnostics if evaluation.load is not None else ():
        typer.echo(f"note: {found.path}: {found.message}", err=True)
    limits = limits_line(stack, evaluation, definitions, scenario)
    typer.echo(f"\n{limits}   Next: {following}")
