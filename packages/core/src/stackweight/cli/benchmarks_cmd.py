"""``stackweight benchmarks``: check the benchmark library and write its sources page."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated

import typer

from stackweight.benchmarks.library import library_issues, sources_markdown
from stackweight.benchmarks.source import BenchmarkLoadError, LibraryBenchmarks

__all__ = ["benchmarks_app"]

benchmarks_app = typer.Typer(help="Check the benchmark library.", no_args_is_help=True)


@benchmarks_app.command("validate")
def validate_benchmarks(
    directory: Annotated[
        Path | None,
        typer.Option(
            "--dir",
            help="Benchmark directory to check; the shipped library when left out.",
            exists=True,
            file_okay=False,
        ),
    ] = None,
    write_sources: Annotated[
        Path | None,
        typer.Option(
            "--write-sources",
            help="Write the Markdown sources page here.",
            dir_okay=False,
        ),
    ] = None,
) -> None:
    """Check every entry: schema, unique ids, source URL and date, and units."""
    try:
        library = (
            LibraryBenchmarks.load_dir(directory)
            if directory is not None
            else LibraryBenchmarks.load_builtin()
        )
    except BenchmarkLoadError as e:
        for where, message in e.issues:
            typer.echo(f"{where}: {message}", err=True)
        typer.echo(f"{len(e.issues)} problem(s) found", err=True)
        raise typer.Exit(code=1) from None
    entries = library.entries
    issues = library_issues(entries)
    for where, message in issues:
        typer.echo(f"{where}: {message}", err=True)
    if issues:
        typer.echo(f"{len(issues)} problem(s) found", err=True)
        raise typer.Exit(code=1)
    typer.echo(f"benchmark library is valid: {len(entries)} entries")
    if write_sources is not None:
        write_sources.write_text(sources_markdown(entries), encoding="utf-8")
        typer.echo(f"wrote {write_sources}")
