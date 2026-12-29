"""``stackweight parse``: parse a stack directory or zip into a ParsedStack JSON file."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer

from stackweight.cli.parse_cmd import (
    EXIT_STACK_ERROR,
    ClusterSettings,
    EnvironmentName,
    ExtraVars,
    VarFiles,
    Vars,
    Workspace,
    parse_options,
    parse_other,
    parse_path,
)
from stackweight.cli.stack_inputs import (
    Also,
    InputFailure,
    Regions,
    warn_about_values,
    with_others,
    with_regions,
)
from stackweight.errors import StackweightError
from stackweight.history.plain import count_word
from stackweight.history.system import SystemSettings

__all__ = ["parse_cmd"]


def parse_cmd(
    path: Annotated[
        Path,
        typer.Argument(
            help="Stack directory or .zip archive.", exists=True, file_okay=True, dir_okay=True
        ),
    ],
    out: Annotated[Path, typer.Option("--out", help="File to write the ParsedStack JSON to.")],
    var_file: VarFiles = None,
    var: Vars = None,
    workspace: Workspace = "default",
    extra_var: ExtraVars = None,
    cluster: ClusterSettings = None,
    env: EnvironmentName = None,
    region: Regions = None,
    also: Also = None,
) -> None:
    """Parse a stack into a ParsedStack JSON file."""
    options = parse_options(var_file, var, workspace, extra_var, cluster, env)
    try:
        stack = parse_path(path, options)
        stack = with_others(stack, also or (), SystemSettings(), lambda p: parse_other(p, options))
        stack = with_regions(stack, region or ())
    except (InputFailure, StackweightError, NotADirectoryError) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=EXIT_STACK_ERROR) from None
    warn_about_values(stack)
    data = stack.model_dump(mode="json", by_alias=True)
    try:
        out.write_text(
            json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8"
        )
    except OSError as exc:
        typer.echo(f"error: cannot write {out}: {exc.strerror}", err=True)
        raise typer.Exit(code=EXIT_STACK_ERROR) from None
    typer.echo(
        f"wrote {out}: {count_word(len(stack.resources), 'resource')}, "
        f"{count_word(len(stack.unknowns), 'unknown')}, "
        f"{count_word(len(stack.warnings), 'warning')}"
    )
