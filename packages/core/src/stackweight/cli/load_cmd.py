"""``stackweight load``: response times, limits, and what a load profile does to a stack.

It evaluates the stack as ``stackweight evaluate`` does and shows the load side: how long each
action takes at average and peak load, how far each limit goes, and, with a load profile, the
simulation over time: scaling, queues, credits, what breaks first and what would hold. Price
snapshots are optional; without one costs and the machine sizes read from it are not known.

Exit codes: 0 on success, 1 when an input cannot be used, 2 for a usage error, and 3 with
``--check`` when something breaks.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Final

import typer

from stackweight.cli.evaluate_cmd import (
    EvaluationFiles,
    ProfileCsv,
    ProfileSpec,
    run_evaluation,
)
from stackweight.cli.load_table import render_load
from stackweight.cli.parse_cmd import ExtraVars, VarFiles, Vars, Workspace, parse_options
from stackweight.cli.progress_line import Quiet
from stackweight.cli.stack_inputs import EXIT_ERROR, InputFailure, OutputFormat, write_output
from stackweight.scenario.evaluator import Evaluation, load_json

__all__ = ["EXIT_BREAKS", "load_cmd"]

EXIT_BREAKS: Final = 3
"""Exit code of ``--check`` when the profile breaks something."""


def _summary(evaluation: Evaluation) -> str:
    if evaluation.timeline is None:
        return "no load profile"
    found = evaluation.timeline.summary.first_problem
    return f"breaks first: {found}" if found is not None else "nothing breaks"


def load_cmd(
    path: Annotated[
        Path,
        typer.Argument(
            help="Stack directory, .zip archive, or ParsedStack JSON file from stackweight parse.",
            exists=True,
        ),
    ],
    definitions: Annotated[
        Path,
        typer.Option(
            "--definitions",
            help="Load definition file: drivers, actions, relations and runtime.",
            metavar="FILE",
            exists=True,
            dir_okay=False,
        ),
    ],
    prices: Annotated[
        list[Path] | None,
        typer.Option(
            "--prices",
            help="Price snapshot file, one per provider. Without one costs are left out.",
            metavar="FILE",
            exists=True,
            dir_okay=False,
        ),
    ] = None,
    profile: ProfileSpec = None,
    profile_csv: ProfileCsv = None,
    scenario: Annotated[
        Path | None,
        typer.Option(
            "--scenario",
            help="YAML or JSON scenario: overrides, toggles, fills, load inputs and pricing.",
            exists=True,
            dir_okay=False,
        ),
    ] = None,
    benchmarks: Annotated[
        Path | None,
        typer.Option(
            "--benchmarks",
            help="Benchmark directory to use instead of the library shipped with the package.",
            metavar="DIR",
            exists=True,
            file_okay=False,
        ),
    ] = None,
    top: Annotated[int, typer.Option("--top", help="Limits to list in the table.", min=1)] = 10,
    assumptions: Annotated[
        bool,
        typer.Option("--assumptions", help="List every figure the simulation used, with sources."),
    ] = False,
    check: Annotated[
        bool,
        typer.Option("--check", help="Exit with code 3 when the profile breaks something."),
    ] = False,
    output_format: Annotated[
        OutputFormat, typer.Option("--format", help="Output format.")
    ] = OutputFormat.TABLE,
    out: Annotated[
        Path | None,
        typer.Option("--out", help="Write the output to this file instead of standard output."),
    ] = None,
    catalog: Annotated[
        Path | None,
        typer.Option(
            "--catalog",
            help="Catalog directory to use instead of the one shipped with the package.",
            file_okay=False,
        ),
    ] = None,
    var_file: VarFiles = None,
    var: Vars = None,
    workspace: Workspace = "default",
    extra_var: ExtraVars = None,
    quiet: Quiet = False,
) -> None:
    """Show response times, limits and what a load over time does to a stack."""
    options = parse_options(var_file, var, workspace, extra_var)
    flags_given = bool(var_file or var or extra_var) or workspace != "default"
    files = EvaluationFiles(prices or [], definitions, scenario, None, None, benchmarks, catalog)
    try:
        chosen, evaluation = run_evaluation(
            path,
            files,
            options,
            flags_given,
            with_sweep=False,
            quiet=quiet,
            profile=profile,
            profile_csv=profile_csv,
        )
    except InputFailure as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=EXIT_ERROR) from None
    text = (
        load_json(evaluation)
        if output_format is OutputFormat.JSON
        else render_load(evaluation, chosen.name, top, assumptions=assumptions)
    )
    write_output(text, out, _summary(evaluation))
    if check and evaluation.timeline is not None and not evaluation.timeline.summary.holds:
        raise typer.Exit(code=EXIT_BREAKS)
