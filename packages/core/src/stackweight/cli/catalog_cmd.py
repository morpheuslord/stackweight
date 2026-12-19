"""Catalog and schema commands. Only ``schema export`` exists so far."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from stackweight.schema.export import write_schema

schema_app = typer.Typer(help="Work with the published ParsedStack schema.", no_args_is_help=True)


@schema_app.command("export")
def export_schema(
    path: Annotated[Path, typer.Argument(help="File to write the JSON Schema to.")],
) -> None:
    """Write the ParsedStack JSON Schema to PATH."""
    write_schema(path)
    typer.echo(f"wrote {path}")
