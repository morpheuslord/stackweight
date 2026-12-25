"""``stackweight define``: ask only what the scan cannot tell and write it to the load file.

The load file says what users do. This command compares it with the code, asks about what is
new, one question at a time, and adds the answers without touching anything else in the file.
In a script, ``--set`` gives answers and ``--yes`` takes the suggestion for the rest.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Annotated, Final, NamedTuple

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
from stackweight.cli.parse_cmd import (
    ClusterSettings,
    ExtraVars,
    VarFiles,
    Vars,
    Workspace,
    parse_options,
)
from stackweight.cli.stack_inputs import (
    EXIT_ERROR,
    Also,
    CopyNames,
    InputFailure,
    SystemFlags,
    load_system,
    read_text,
)
from stackweight.define import AnswerError, CopyPlan, Plan, Written, parts_of, write_load
from stackweight.errors import StackweightError
from stackweight.history.system import SystemSettings, arrange
from stackweight.load.definitions import compile_definitions
from stackweight.load.schema import DefinitionError
from stackweight.models.parsed_stack import ParsedStack
from stackweight.pricing.snapshot_source import SnapshotPriceSource
from stackweight.scenario.evaluator import Evaluator

__all__ = [
    "EXIT_QUESTIONS",
    "Asking",
    "Defined",
    "define",
    "define_cmd",
    "interactive",
    "save_text",
    "show_result",
]

EXIT_QUESTIONS: Final = 2
"""Exit code when questions are left and nobody can answer them."""
LOAD_FILE: Final = "load.yaml"


def interactive() -> bool:
    """Whether a person can answer: on a terminal, and never in CI."""
    return sys.stdin.isatty() and not os.environ.get("CI")


def _assignments(texts: list[str] | None) -> dict[str, str]:
    out: dict[str, str] = {}
    for text in texts or []:
        key, mark, value = text.partition("=")
        if not mark or not key.strip():
            msg = f"--set takes key=value, not {text!r}"
            raise typer.BadParameter(msg)
        out[key.strip()] = value.strip()
    return out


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
    for found in evaluation.load.diagnostics if evaluation.load is not None else ():
        typer.echo(f"note: {found.path}: {found.message}", err=True)
    limits = limits_line(stack, evaluation, definitions, scenario)
    typer.echo(f"\n{limits}   Next: {following}")


def define_cmd(
    path: Annotated[
        Path | None,
        typer.Argument(
            help="Directory, .zip archive or ParsedStack JSON file to ask about. The current "
            "directory when not given.",
            exists=True,
            show_default=False,
        ),
    ] = None,
    load: Annotated[
        Path | None,
        typer.Option(
            "--load",
            help="The load file to read and write. load.yaml when not given.",
            metavar="FILE",
            dir_okay=False,
            show_default=False,
        ),
    ] = None,
    answers: Annotated[
        list[str] | None,
        typer.Option(
            "--set",
            help="An answer as key=value, such as users=5000. Repeat for more. --list shows the "
            "keys.",
            metavar="KEY=VALUE",
        ),
    ] = None,
    yes: Annotated[
        bool, typer.Option("--yes", "-y", help="Take the suggestion for everything not given.")
    ] = False,
    edit: Annotated[
        bool, typer.Option("--edit", help="Ask for the numbers in the load file again as well.")
    ] = False,
    show: Annotated[
        bool, typer.Option("--list", help="Print the questions with their keys as JSON, and stop.")
    ] = False,
    var_file: VarFiles = None,
    var: Vars = None,
    workspace: Workspace = "default",
    extra_var: ExtraVars = None,
    cluster: ClusterSettings = None,
    also: Also = None,
    copy: CopyNames = None,
) -> None:
    """Ask what the scan cannot tell, such as how many users there are, and write the load file."""
    options = parse_options(var_file, var, workspace, extra_var, cluster)
    flags_given = bool(var_file or var or extra_var or cluster) or workspace != "default"
    file = load if load is not None else Path(LOAD_FILE)
    try:
        stack = load_system(
            path or Path(),
            options,
            flags_given,
            SystemFlags(also or (), copy or ()),
            tell_copies=False,
        )
        text = read_text(file) if file.exists() else None
        done = define(
            stack,
            SystemSettings(roles=dict.fromkeys(copy or (), "copy")),
            text,
            Asking(_assignments(answers), yes=yes, edit=edit, show=show, file=str(file)),
        )
        if done is None:
            return
        if done.written.changed:
            save_text(file, done.written.text)
        flags = [
            *(f"--copy {name}" for name in done.new_copies if name not in (copy or ())),
            *(f"--cluster {text}" for text in done.cluster_flags),
        ]
        given = " ".join([str(path) if path is not None else ".", *flags])
        show_result(done, f"stackweight evaluate {given} --definitions {file} --prices FILE")
    except (InputFailure, StackweightError) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=EXIT_ERROR) from None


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
    return Defined(stack, settings, write_load(plan, _ask(plan, answers, how)))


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


def save_text(file: Path, text: str) -> None:
    """Write the load file in one step, so a crash leaves the old one."""
    fresh = file.with_name(f".{file.name}.new")
    try:
        fresh.write_text(text, encoding="utf-8")
        fresh.replace(file)
    except OSError as exc:
        fresh.unlink(missing_ok=True)
        msg = f"cannot write {file}: {exc.strerror}"
        raise InputFailure(msg) from None
