"""``stackweight access``: who can reach each resource and what each role may do.

Exit codes: 0 on success, 1 when the stack or catalog cannot be used, the output cannot be
written, or ``--fail-on-findings`` is given and a warning was found, 2 for a usage error.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Annotated, Final

import typer

from stackweight.access import AccessMap, PrivateWay, Reach, RolePermission, access_map
from stackweight.cli.parse_cmd import (
    ClusterSettings,
    EnvironmentName,
    ExtraVars,
    VarFiles,
    Vars,
    Workspace,
    parse_options,
)
from stackweight.cli.stack_inputs import (
    EXIT_ERROR,
    InputFailure,
    OutputFormat,
    load_catalog,
    load_stack,
    write_output,
)
from stackweight.errors import StackweightError
from stackweight.graph.build import build_graph
from stackweight.history.plain import count_word
from stackweight.providers import provider_label

__all__ = ["access_cmd", "render_access"]

_LEVELS: Final = {
    "internet": "anyone on the internet",
    "cloudflare": "Cloudflare only",
    "cloudfront": "CloudFront only",
    "addresses": "named addresses only",
    "network": "inside its network only",
    "closed": "nobody",
    "unknown": "not known",
}
_SHOWN_ACTIONS: Final = 3


def access_cmd(
    path: Annotated[
        Path,
        typer.Argument(
            help="Stack directory, .zip archive, or ParsedStack JSON file from stackweight parse.",
            exists=True,
        ),
    ],
    output_format: Annotated[
        OutputFormat, typer.Option("--format", help="Output format.")
    ] = OutputFormat.TABLE,
    out: Annotated[
        Path | None,
        typer.Option("--out", help="Write the output to this file instead of standard output."),
    ] = None,
    fail_on_findings: Annotated[
        bool,
        typer.Option("--fail-on-findings", help="Exit with 1 when a warning was found, for CI."),
    ] = False,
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
) -> None:
    """Show who can reach each resource and what each role may do, from the stack's own rules."""
    options = parse_options(var_file, var, workspace, extra_var, cluster, env)
    flags_given = bool(var_file or var or extra_var or cluster or env) or workspace != "default"
    try:
        stack = load_stack(path, options, flags_given)
        found, _ = access_map(build_graph(stack, load_catalog(catalog)))
    except StackweightError as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=EXIT_ERROR) from None
    except InputFailure as exc:
        typer.echo(f"error: {exc}", err=True)
        raise typer.Exit(code=EXIT_ERROR) from None
    warnings = sum(1 for f in found.findings if f.severity == "warning")
    text = (
        found.model_dump_json(indent=2) + "\n"
        if output_format is OutputFormat.JSON
        else render_access(found)
    )
    write_output(
        text, out, f"{count_word(len(found.reach), 'resource')}, {count_word(warnings, 'warning')}"
    )
    if fail_on_findings and warnings:
        raise typer.Exit(code=EXIT_ERROR)


def _reach_row(reach: Reach) -> tuple[str, str, str]:
    allowed = []
    for origin in reach.origins:
        name = origin.name if origin.name is not None else "any address"
        allowed.append(name if origin.ports == "all" else f"{name} on {origin.ports}")
    return reach.address, _LEVELS[reach.level], "; ".join(allowed) or "-"


def _private_row(way: PrivateWay) -> tuple[str, str, str, str]:
    targets = ", ".join(way.targets)
    where = f"{way.reaches} ({targets})" if way.reaches and targets else way.reaches or targets
    if where and way.ports != "all":
        where += f" on {way.ports}"
    who = ", ".join(way.who) or "not known"
    return way.address, provider_label(way.service), who, where or "-"


def _permission_row(item: RolePermission) -> tuple[str, str, str]:
    actions = ", ".join(item.actions[:_SHOWN_ACTIONS])
    more = len(item.actions) - _SHOWN_ACTIONS
    if more > 0:
        actions += f" and {more} more"
    if not item.known:
        actions = actions or f"not known ({item.policy})"
    where = ", ".join(item.targets) or ("any resource" if item.resource == "*" else item.resource)
    return item.holder, f"{'not ' if item.effect == 'deny' else ''}{actions}", where or "-"


def _columns(rows: Sequence[tuple[str, ...]]) -> list[str]:
    widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
    return ["  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)).rstrip() for row in rows]


def render_access(found: AccessMap) -> str:
    """Return the access map as plain text."""
    lines: list[str] = []
    if found.reach:
        rows = [("RESOURCE", "REACHED BY", "ALLOWED IN"), *map(_reach_row, found.reach)]
        lines.extend(["Who can reach what:", *_columns(rows)])
    else:
        lines.append("Who can reach what: nothing in this stack listens on a network")
    if found.private:
        ways = [("SAID BY", "THROUGH", "WHO GETS IN", "TO"), *map(_private_row, found.private)]
        lines.extend(["", "Ways in that are not open to the internet:", *_columns(ways)])
        machines = sorted(
            {f"{provider_label(w.service)}: {m}" for w in found.private for m in w.runs_on}
        )
        lines.extend(f"  runs on {m}" for m in machines)
        notes = {f"  {w.address}: {w.note}": None for w in found.private if w.note}
        lines.extend(notes)
    if found.permissions:
        rows = [("RESOURCE", "MAY DO", "ON"), *map(_permission_row, found.permissions)]
        lines.extend(["", "What each role may do:", *_columns(rows)])
    lines.extend(["", "Findings: none" if not found.findings else "Findings:"])
    lines.extend(f"  {f.severity}: {f.message}" for f in found.findings)
    return "\n".join(lines) + "\n"
