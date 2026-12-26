"""``stackweight load``: response times, limits, and what a load profile does to a stack.

It evaluates the stack as ``stackweight evaluate`` does and shows the load side: how long each
action takes at average and peak load, how far each limit goes, and, with a load profile, the
simulation over time: scaling, queues, credits, what breaks first and what would hold. Price
snapshots are optional; without one costs and the machine sizes read from it are not known.

Exit codes: 0 on success, 1 when an input cannot be used, 2 for a usage error, and 3 with
``--check`` when something breaks or a goal is missed.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Final

import typer

from stackweight.cli.evaluate_cmd import (
    Evaluated,
    EvaluationFiles,
    ProfileCsv,
    ProfileSpec,
    run_evaluation,
)
from stackweight.cli.flow_table import render_flow
from stackweight.cli.load_table import render_load
from stackweight.cli.parse_cmd import (
    ClusterSettings,
    EnvironmentName,
    ExtraVars,
    VarFiles,
    Vars,
    Workspace,
    parse_options,
)
from stackweight.cli.progress_line import Quiet
from stackweight.cli.stack_inputs import (
    EXIT_ERROR,
    Also,
    CopyNames,
    InputFailure,
    OutputFormat,
    Regions,
    SystemFlags,
    write_output,
)
from stackweight.history.flow import Flow, flow
from stackweight.scenario.evaluator import Evaluation, load_json

__all__ = ["EXIT_BREAKS", "load_cmd"]

EXIT_BREAKS: Final = 3
"""Exit code of ``--check`` when something breaks or a goal is missed."""
_GOALS: Final = ("slow", "errors", "queue_age")
"""The findings that say a goal is missed."""
_FULL: Final = 1.0 + 1e-9


def _failures(evaluation: Evaluation, goal_ms: float | None) -> list[str]:
    """Say what breaks and which goals are missed: over the profile, or at the peak without one."""
    if evaluation.timeline is not None:
        found = evaluation.timeline.findings
        return [f.message for f in found if f.severity == "breaks" or f.kind in _GOALS]
    load = evaluation.load
    if load is None:
        return []
    out = [
        f"{u.address}: {u.label} is {u.use_peak:.0%} used at the peak."
        for u in load.limits
        if u.use_peak > _FULL
    ]
    for entry in load.latency:
        if entry.load != "peak":
            continue
        if entry.limited_by:
            full = ", ".join(entry.limited_by)
            out.append(f"{entry.action}: has no response time at the peak, because of {full}.")
        elif goal_ms is not None and (entry.p95_ms or 0.0) > goal_ms:
            out.append(
                f"{entry.action}: 95% of the requests take up to {entry.p95_ms:,.0f} ms at the "
                f"peak, over the goal of {goal_ms:,.0f} ms."
            )
    return out


def _summary(evaluation: Evaluation) -> str:
    if evaluation.timeline is None:
        return "no load profile"
    found = evaluation.timeline.summary.first_problem
    return f"breaks first: {found}" if found is not None else "nothing breaks"


def _follow(found: Evaluated, action: str, times: float) -> Flow:
    """Follow one action; end the command when there is no such action."""
    inputs = found.scenario.load_inputs
    try:
        return flow(
            found.evaluation,
            action,
            times,
            stack=found.stack,
            definitions=found.definitions,
            inputs=inputs,
        )
    except ValueError as exc:
        known = ", ".join(found.definitions.doc.actions) or "none"
        typer.echo(f"error: {exc} (there are: {known})", err=True)
        raise typer.Exit(code=EXIT_ERROR) from None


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
            help="Directory with your own benchmarks. What you measured goes before the shipped "
            "library; other figures replace it.",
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
        typer.Option(
            "--check",
            help="Exit with code 3 when something breaks or a goal is missed, over the profile or, "
            "without one, at the peak.",
        ),
    ] = False,
    follow: Annotated[
        str | None,
        typer.Option(
            "--follow",
            help="Follow this action through every deployment and cloud it sets work off in.",
            metavar="ACTION",
        ),
    ] = None,
    times: Annotated[
        float,
        typer.Option(
            "--times",
            help="With --follow: how many times today's rate the action has.",
            min=0.001,
            max=1e9,
        ),
    ] = 1.0,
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
    cluster: ClusterSettings = None,
    env: EnvironmentName = None,
    region: Regions = None,
    also: Also = None,
    copy: CopyNames = None,
    quiet: Quiet = False,
) -> None:
    """Show response times, limits and what a load over time does to a stack."""
    options = parse_options(var_file, var, workspace, extra_var, cluster, env)
    flags_given = bool(var_file or var or extra_var or cluster or env) or workspace != "default"
    files = EvaluationFiles(prices or [], definitions, scenario, None, None, benchmarks, catalog)
    try:
        found = run_evaluation(
            path,
            files,
            options,
            flags_given,
            with_sweep=False,
            quiet=quiet,
            profile=profile,
            profile_csv=profile_csv,
            system=SystemFlags(also or (), copy or (), region or ()),
        )
    except InputFailure as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=EXIT_ERROR) from None
    evaluation = found.evaluation
    followed = _follow(found, follow, times) if follow is not None else None
    if output_format is OutputFormat.JSON:
        text = found.json(load_json)
        if followed is not None:
            data = json.loads(text) | {"flow": followed.model_dump(mode="json")}
            text = json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    elif followed is not None:
        text = "\n".join(render_flow(followed)) + "\n"
    else:
        text = render_load(
            evaluation, found.scenario.name, top, assumptions=assumptions, system=found.lines()
        )
    write_output(text, out, _summary(evaluation))
    if check:
        failures = _failures(evaluation, found.definitions.doc.goals.p95)
        for line in failures:
            typer.echo(f"check: {line}", err=True)
        if failures:
            raise typer.Exit(code=EXIT_BREAKS)
