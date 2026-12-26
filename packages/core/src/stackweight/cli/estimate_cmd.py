"""``stackweight estimate``: price a stack with price snapshot files.

The stack is a directory or zip archive, which is parsed first, or a ParsedStack JSON file
written by ``stackweight parse``. The graph is built with the catalog, then the estimate
engine prices it with the snapshots given in ``--prices``.

Exit codes: 0 on success, 1 when the stack, a snapshot, the catalog or an input file
cannot be used or the output cannot be written, 2 for a usage error.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from stackweight.cli.estimate_table import money, render_table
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
    OutputFormat,
    Regions,
    SystemFlags,
    load_catalog,
    load_system,
    read_text,
    warn_about_gaps,
    warn_about_services,
    write_output,
)
from stackweight.cli.system_table import system_lines, with_copies
from stackweight.errors import StackweightError
from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.engine import EstimateEngine
from stackweight.estimate.files import load_adjustments, load_usage
from stackweight.estimate.model import Estimate, estimate_json
from stackweight.graph.build import build_graph
from stackweight.history.system import copies, copy_stack, live_stack
from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.base import ParseOptions
from stackweight.pricing.snapshot_source import SnapshotPriceSource

__all__ = ["estimate_cmd"]


def _run(
    path: Path,
    snapshots: list[Path],
    usage_file: Path | None,
    adjustments_file: Path | None,
    catalog_dir: Path | None,
    options: ParseOptions,
    parse_flags_given: bool,
    quiet: bool,
    system: SystemFlags,
) -> tuple[Estimate, ParsedStack, dict[str, Estimate]]:
    try:
        catalog = load_catalog(catalog_dir)
        prices = SnapshotPriceSource.load(snapshots)
        usage = load_usage(read_text(usage_file)) if usage_file else {}
        adjustments = (
            load_adjustments(read_text(adjustments_file))
            if adjustments_file
            else PricingAdjustments()
        )
        stack = load_system(path, options, parse_flags_given, system)
        graph = build_graph(live_stack(stack), catalog)
        others = {name: build_graph(copy_stack(stack, name), catalog) for name in copies(stack)}
    except StackweightError as exc:
        raise InputFailure(str(exc)) from None
    warn_about_gaps([graph, *others.values()], prices, usage, catalog)
    engine = EstimateEngine(catalog, prices)
    with ProgressLine(quiet=quiet) as line:
        live = engine.estimate(graph, usage, adjustments, on_resource=line.stage("pricing"))
    apart = {n: engine.estimate(g, usage, adjustments) for n, g in others.items()}
    warn_about_services([live, *apart.values()], [graph, *others.values()], prices)
    return live, stack, apart


def estimate_cmd(
    path: Annotated[
        Path,
        typer.Argument(
            help="Stack directory, .zip archive, or ParsedStack JSON file from stackweight parse.",
            exists=True,
        ),
    ],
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
    usage: Annotated[
        Path | None,
        typer.Option(
            "--usage",
            help="YAML or JSON file of monthly usage figures per resource address.",
            exists=True,
            dir_okay=False,
        ),
    ] = None,
    adjustments: Annotated[
        Path | None,
        typer.Option(
            "--adjustments",
            help="YAML or JSON file of discounts, commitments, range and display currency.",
            exists=True,
            dir_okay=False,
        ),
    ] = None,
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
    """Estimate the monthly cost of a stack from price snapshot files."""
    options = parse_options(var_file, var, workspace, extra_var, cluster, env)
    flags_given = bool(var_file or var or extra_var or cluster or env) or workspace != "default"
    try:
        flags = SystemFlags(also or (), copy or (), region or ())
        estimate, stack, others = _run(
            path, prices, usage, adjustments, catalog, options, flags_given, quiet, flags
        )
    except InputFailure as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=EXIT_ERROR) from None
    text = (
        with_copies(
            estimate_json(estimate),
            stack,
            {n: e.model_dump(mode="json") for n, e in others.items()},
        )
        if output_format is OutputFormat.JSON
        else render_table(estimate, system_lines(stack, estimate, others))
    )
    write_output(text, out, f"total {money(estimate.totals.total_usd)} USD per month")
