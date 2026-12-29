"""Commands under ``catalog`` (``validate``, ``coverage``, ``missing``) and ``schema export``.

``schema export-definitions`` writes the definition file schema the web script editor uses.
"""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from stackweight.catalog.coverage import coverage_report, provider_types
from stackweight.catalog.loader import Catalog
from stackweight.catalog.missing import missing_report, put_between_marks
from stackweight.errors import StackweightError
from stackweight.schema.definitions import write_definitions_schema
from stackweight.schema.export import write_schema

schema_app = typer.Typer(
    help="Work with the published ParsedStack and definition file schemas.", no_args_is_help=True
)
catalog_app = typer.Typer(help="Check and report on the cost catalog.", no_args_is_help=True)

CatalogDir = Annotated[
    Path | None,
    typer.Option(
        "--dir",
        help="Catalog directory to use instead of the one shipped with the package.",
        file_okay=False,
    ),
]


@schema_app.command("export")
def export_schema(
    path: Annotated[Path, typer.Argument(help="File to write the JSON Schema to.")],
) -> None:
    """Write the ParsedStack JSON Schema to PATH."""
    write_schema(path)
    typer.echo(f"wrote {path}")


@schema_app.command("export-definitions")
def export_definitions_schema(
    path: Annotated[Path, typer.Argument(help="File to write the JSON Schema to.")],
) -> None:
    """Write the definition file JSON Schema to PATH, for the web script editor."""
    write_definitions_schema(path)
    typer.echo(f"wrote {path}")


def _load(directory: Path | None) -> Catalog:
    try:
        return Catalog.load_builtin() if directory is None else Catalog.load_dir(directory)
    except StackweightError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None


@catalog_app.command("validate")
def validate_catalog(directory: CatalogDir = None) -> None:
    """Check every catalog file and list each problem as PATH: MESSAGE."""
    catalog = _load(directory)
    issues = catalog.validate()
    for issue in issues:
        typer.echo(f"{issue.path}: {issue.message}", err=True)
    if issues:
        typer.echo(f"{len(issues)} problem(s) found", err=True)
        raise typer.Exit(code=1)
    typer.echo(
        f"catalog is valid: {len(catalog.cost_models())} cost models, "
        f"{len(catalog.free_types())} free types, {len(catalog.hidden_rules())} hidden-cost rules"
    )


@catalog_app.command("coverage")
def catalog_coverage(
    out: Annotated[
        Path | None, typer.Option("--out", help="Write the Markdown report here.", dir_okay=False)
    ] = None,
    provider_schema: Annotated[
        list[Path] | None,
        typer.Option(
            "--provider-schema",
            help="Output of 'terraform providers schema -json'; lists types not covered yet.",
            exists=True,
            dir_okay=False,
        ),
    ] = None,
    provider_version: Annotated[
        list[str] | None,
        typer.Option(
            "--provider-version",
            help="Provider version the schema came from, as PROVIDER=VERSION (aws=6.0.0).",
        ),
    ] = None,
    directory: CatalogDir = None,
) -> None:
    """Report what the catalog covers, as Markdown on standard output or in --out."""
    catalog = _load(directory)
    versions: dict[str, str] = {}
    for item in provider_version or []:
        name, sep, version = item.partition("=")
        if not sep or not name or not version:
            typer.echo(f"--provider-version must be PROVIDER=VERSION, got {item!r}", err=True)
            raise typer.Exit(code=2)
        versions[name] = version
    try:
        types = provider_types(provider_schema or [])
    except StackweightError as e:
        typer.echo(str(e), err=True)
        raise typer.Exit(code=1) from None
    report = coverage_report(catalog, types or None, versions)
    if out is None:
        typer.echo(report, nl=False)
    else:
        out.write_text(report, encoding="utf-8")
        typer.echo(f"wrote {out}")


@catalog_app.command("missing")
def catalog_missing(
    out: Annotated[
        Path | None,
        typer.Option(
            "--out",
            help="Page to write to. When it exists, only the part between the two marks changes.",
            dir_okay=False,
        ),
    ] = None,
    directory: CatalogDir = None,
) -> None:
    """Report what has no price and why, as Markdown on standard output or in --out."""
    report = missing_report(_load(directory))
    if out is None:
        typer.echo(report, nl=False)
        return
    try:
        page = (
            put_between_marks(out.read_text(encoding="utf-8"), report) if out.exists() else report
        )
    except StackweightError as e:
        typer.echo(f"{out}: {e}", err=True)
        raise typer.Exit(code=1) from None
    out.write_text(page, encoding="utf-8")
    typer.echo(f"wrote {out}")
