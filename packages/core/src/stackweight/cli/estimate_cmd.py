"""``stackweight estimate``: price a stack with price snapshot files.

The stack is a directory or zip archive, which is parsed first, or a ParsedStack JSON file
written by ``stackweight parse``. The graph is built with the catalog, then the estimate
engine prices it with the snapshots given in ``--prices``.

Exit codes: 0 on success, 1 when the stack, a snapshot, the catalog or an input file
cannot be used or the output cannot be written, 2 for a usage error.
"""

from __future__ import annotations

import zipfile
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Final

import typer
from pydantic import ValidationError

from stackweight.catalog.loader import Catalog
from stackweight.cli.estimate_table import money, render_table
from stackweight.cli.parse_cmd import (
    ExtraVars,
    VarFiles,
    Vars,
    Workspace,
    parse_options,
    parse_path,
)
from stackweight.errors import StackweightError
from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.engine import EstimateEngine
from stackweight.estimate.files import load_adjustments, load_usage
from stackweight.estimate.model import Estimate, UsageMap, estimate_json
from stackweight.graph.build import StackGraph, build_graph
from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.base import ParseOptions
from stackweight.pricing.snapshot_source import SnapshotPriceSource

__all__ = ["estimate_cmd"]

EXIT_ERROR: Final = 1
"""Exit code when an input cannot be used or the output cannot be written."""


class OutputFormat(StrEnum):
    """Output formats of ``stackweight estimate``."""

    TABLE = "table"
    JSON = "json"


class _Failure(Exception):
    """Ends the command with exit code 1 after the message is printed."""


def _load_stack(path: Path, options: ParseOptions, parse_flags_given: bool) -> ParsedStack:
    if path.is_dir() or zipfile.is_zipfile(path):
        try:
            return parse_path(path, options)
        except (StackweightError, NotADirectoryError) as exc:
            raise _Failure(str(exc)) from None
    if parse_flags_given:
        typer.echo(
            "warning: --var-file, --var, --workspace and --extra-var apply only when parsing; "
            f"{path.name} is already parsed",
            err=True,
        )
    try:
        return ParsedStack.model_validate_json(path.read_bytes())
    except ValidationError:
        msg = f"{path} is not a stack directory, a zip archive or a ParsedStack JSON file"
        raise _Failure(msg) from None
    except OSError as exc:
        raise _Failure(f"cannot read {path}: {exc.strerror}") from None


def _read(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise _Failure(f"cannot read {path}: {exc}") from None


def _catalog(directory: Path | None) -> Catalog:
    if directory is None:
        return Catalog.load_builtin()
    catalog = Catalog.load_dir(directory)
    issues = catalog.validate()
    if issues:
        listed = "; ".join(f"{i.path}: {i.message}" for i in issues[:5])
        more = f" (and {len(issues) - 5} more)" if len(issues) > 5 else ""
        raise _Failure(f"catalog {directory} has problems: {listed}{more}")
    return catalog


def _warn_about_gaps(graph: StackGraph, prices: SnapshotPriceSource, usage: UsageMap) -> None:
    providers = {r.provider for r in graph.resources.values() if r.mode != "data"}
    for provider in sorted(providers - set(prices.providers)):
        typer.echo(
            f"warning: no price snapshot for {provider}; its resources are not priced",
            err=True,
        )
    for address in sorted(set(usage) - set(graph.resources)):
        typer.echo(f"warning: usage for {address} matches no resource", err=True)


def _run(
    path: Path,
    snapshots: list[Path],
    usage_file: Path | None,
    adjustments_file: Path | None,
    catalog_dir: Path | None,
    options: ParseOptions,
    parse_flags_given: bool,
) -> Estimate:
    try:
        catalog = _catalog(catalog_dir)
        prices = SnapshotPriceSource.load(snapshots)
        usage = load_usage(_read(usage_file)) if usage_file else {}
        adjustments = (
            load_adjustments(_read(adjustments_file)) if adjustments_file else PricingAdjustments()
        )
        stack = _load_stack(path, options, parse_flags_given)
        graph = build_graph(stack, catalog)
    except StackweightError as exc:
        raise _Failure(str(exc)) from None
    _warn_about_gaps(graph, prices, usage)
    return EstimateEngine(catalog, prices).estimate(graph, usage, adjustments)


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
) -> None:
    """Estimate the monthly cost of a stack from price snapshot files."""
    options = parse_options(var_file, var, workspace, extra_var)
    flags_given = bool(var_file or var or extra_var) or workspace != "default"
    try:
        estimate = _run(path, prices, usage, adjustments, catalog, options, flags_given)
    except _Failure as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=EXIT_ERROR) from None
    text = estimate_json(estimate) if output_format is OutputFormat.JSON else render_table(estimate)
    if out is None:
        typer.echo(text, nl=False)
        return
    try:
        out.write_text(text, encoding="utf-8")
    except OSError as exc:
        typer.echo(f"error: cannot write {out}: {exc.strerror}", err=True)
        raise typer.Exit(code=EXIT_ERROR) from None
    typer.echo(f"wrote {out}: total {money(estimate.totals.total_usd)} USD per month")
