"""``stackweight compare``: what changed between two versions of a system, and why.

Each side is a directory, a zip archive or a ParsedStack JSON file. Both are priced with the
same price files unless the later side has its own, so the difference is what the edits cost.
The Markdown is short enough for a comment on a pull request.

Exit codes: 0 on success, 1 when an input cannot be used, 2 for a usage error, 5 when a
``--fail-if`` limit is passed or the later version misses a tag of ``--require-tag``.
"""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path
from typing import Annotated

import typer

from stackweight.cli.compare_table import render_change
from stackweight.cli.evaluate_cmd import read_benchmarks, read_definitions, read_scenario
from stackweight.cli.gate import FailIf, end_if_broken, figures_of, parse_gates
from stackweight.cli.parse_cmd import (
    ClusterSettings,
    EnvironmentName,
    ExtraVars,
    VarFiles,
    Vars,
    Workspace,
    parse_options,
)
from stackweight.cli.progress_line import ProgressLine, Quiet
from stackweight.cli.stack_inputs import (
    EXIT_ERROR,
    Also,
    CopyNames,
    InputFailure,
    Regions,
    SystemFlags,
    Unused,
    load_catalog,
    load_system,
    write_output,
)
from stackweight.cli.tag_rules import RequireTag, parse_tag_rules, tell_untagged
from stackweight.errors import StackweightError
from stackweight.history.explain import explain
from stackweight.history.markdown import change_markdown, headline
from stackweight.history.model import Change
from stackweight.history.version import Version
from stackweight.pricing.snapshot_source import SnapshotPriceSource
from stackweight.scenario.evaluator import Evaluator

__all__ = ["compare_cmd"]

EnvironmentBefore = Annotated[
    str | None,
    typer.Option(
        "--env-a",
        help="The environment to read the earlier version for, such as prod. With --env-b and one "
        "path, two environments of the same code are compared.",
        metavar="NAME",
    ),
]
EnvironmentAfter = Annotated[
    str | None,
    typer.Option("--env-b", help="The environment to read the later version for.", metavar="NAME"),
]

AlsoAfter = Annotated[
    list[str] | None,
    typer.Option(
        "--with-after",
        help=(
            "The same for the later version only: a deployment that is new in it, or the later "
            "code of one given with --with under the same name."
        ),
        metavar="[NAME=]PATH",
    ),
]


def _replaced(parts: list[str], later: list[str]) -> list[str]:
    """Return the deployments of the later version: those of both, or their later code."""
    names = {text.partition("=")[0] for text in later if "=" in text}
    return [p for p in parts if p.partition("=")[0] not in names or "=" not in p] + later


class CompareFormat(StrEnum):
    """Output formats of ``stackweight compare``."""

    TABLE = "table"
    JSON = "json"
    MARKDOWN = "markdown"


def compare_cmd(
    before: Annotated[
        Path,
        typer.Argument(
            help="The version to compare from: directory, .zip archive or ParsedStack JSON file.",
            exists=True,
        ),
    ],
    after: Annotated[
        Path | None,
        typer.Argument(
            help="The version to compare to, in any of the same forms. Leave it out to compare two "
            "environments of the first one with --env-a and --env-b.",
            exists=True,
        ),
    ] = None,
    *,
    prices: Annotated[
        list[Path],
        typer.Option(
            "--prices",
            help="Price snapshot file, one per provider. Repeat for several providers.",
            metavar="FILE",
            exists=True,
            dir_okay=False,
        ),
    ],
    prices_after: Annotated[
        list[Path] | None,
        typer.Option(
            "--prices-after",
            help="Price snapshot files of the later version, to see what price changes did.",
            metavar="FILE",
            exists=True,
            dir_okay=False,
        ),
    ] = None,
    load: Annotated[
        Path | None,
        typer.Option(
            "--load",
            help="Load definition file, for what each version holds. Costs follow it too.",
            metavar="FILE",
            exists=True,
            dir_okay=False,
        ),
    ] = None,
    load_after: Annotated[
        Path | None,
        typer.Option(
            "--load-after",
            help="Load definition file of the later version, when it is another one.",
            metavar="FILE",
            exists=True,
            dir_okay=False,
        ),
    ] = None,
    scenario: Annotated[
        Path | None,
        typer.Option(
            "--scenario",
            help="YAML or JSON scenario to look at both versions under.",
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
    title: Annotated[
        str, typer.Option("--title", help="Heading of the Markdown.")
    ] = "Cost and load",
    output_format: Annotated[
        CompareFormat, typer.Option("--format", help="Output format.")
    ] = CompareFormat.TABLE,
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
    env_before: EnvironmentBefore = None,
    env_after: EnvironmentAfter = None,
    region: Regions = None,
    also: Also = None,
    also_after: AlsoAfter = None,
    copy: CopyNames = None,
    fail_if: FailIf = None,
    require_tag: RequireTag = None,
    quiet: Quiet = False,
) -> None:
    """Show what changed between two versions of a system, and why its cost and load moved."""
    if after is None and not (env_before or env_after):
        msg = "give a second path, or --env-a and --env-b to compare two environments of one"
        raise typer.BadParameter(msg)
    options = parse_options(var_file, var, workspace, extra_var, cluster, env)
    environments = (env_before or env, env_after or env)
    flags_given = bool(var_file or var or extra_var or cluster) or workspace != "default"
    flags_given = flags_given or any(environments)
    try:
        gates, tags = parse_gates(fail_if), parse_tag_rules(require_tag)
        shipped = load_catalog(catalog)
        library = read_benchmarks(benchmarks)
        looked_at = read_scenario(scenario, None)
        old_load = read_definitions(load) if load is not None else None
        new_load = read_definitions(load_after) if load_after is not None else old_load
        kept = also or []
        unused = Unused()
        stacks = [
            load_system(
                p,
                options.model_copy(update={"environment": name}),
                flags_given,
                SystemFlags(parts, copy or (), region or ()),
                unused=unused,
                missing_ok=True,
                # An earlier version may be from before the environment was there.
                environment_ok=name is not None and name == env,
            )
            for p, parts, name in (
                (before, kept, environments[0]),
                (after or before, _replaced(kept, also_after or []), environments[1]),
            )
        ]
        if env and not any(d.environment for s in stacks for d in s.deployments):
            raise InputFailure(f"neither version has an environment called {env}")
        unused.tell()
        evaluator = Evaluator(shipped, SnapshotPriceSource.load(prices), library)
        later = (
            Evaluator(shipped, SnapshotPriceSource.load(prices_after), library)
            if prices_after
            else evaluator
        )
        with ProgressLine(quiet=quiet) as line:
            show = line.stage("pricing")
            change = explain(
                Version(stacks[0], old_load, looked_at, evaluator),
                Version(stacks[1], new_load, looked_at, later),
                progress=show,
            )
    except (InputFailure, StackweightError) as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=getattr(exc, "exit_code", EXIT_ERROR)) from None
    for missing in change.missing_prices:
        typer.echo(f"warning: {missing.said}", err=True)
    write_output(_render(change, output_format, title), out, headline(change))
    end_if_broken(gates, figures_of(change), already=tell_untagged(tags, stacks[1]))


def _render(change: Change, output_format: CompareFormat, title: str) -> str:
    if output_format is CompareFormat.JSON:
        return change.model_dump_json(indent=2) + "\n"
    if output_format is CompareFormat.MARKDOWN:
        return change_markdown(change, title=title)
    return render_change(change)
