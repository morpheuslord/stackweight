"""``stackweight benchmarks``: check capacity figures and add those of a load test."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from enum import StrEnum
from pathlib import Path
from typing import Annotated

import typer
import yaml

from stackweight.benchmarks.importers import IMPORTERS, BenchmarkImportError
from stackweight.benchmarks.library import library_issues, sources_markdown
from stackweight.benchmarks.source import BenchmarkLoadError, LibraryBenchmarks, load_entries
from stackweight.models.values import JSONValue

__all__ = ["benchmarks_app"]

benchmarks_app = typer.Typer(help="Check benchmarks and import your own.", no_args_is_help=True)


class Tool(StrEnum):
    """The tools whose results can be read."""

    PGBENCH = "pgbench"
    SYSBENCH = "sysbench"
    K6 = "k6"
    JMETER = "jmeter"


def _fail(message: str) -> typer.Exit:
    typer.echo(f"error: {message}", err=True)
    return typer.Exit(code=1)


def _tested(given: list[str]) -> dict[str, JSONValue]:
    """Read what was tested. ``true``, ``false`` and numbers are values, the rest is text."""
    out: dict[str, JSONValue] = {}
    for text in given:
        key, mark, raw = text.partition("=")
        if not mark or not key.strip() or not raw.strip():
            msg = f"expected KEY=VALUE, got {text!r}"
            raise typer.BadParameter(msg, param_hint="--match")
        try:
            value = json.loads(raw)
        except ValueError:
            value = raw
        out[key.strip()] = value if isinstance(value, str | int | float | bool) else raw
    return out


@benchmarks_app.command("import")
def import_benchmarks(
    tool: Annotated[Tool, typer.Argument(help="The tool that made the results.")],
    results: Annotated[
        Path, typer.Argument(help="File with its output.", exists=True, dir_okay=False)
    ],
    match: Annotated[
        list[str],
        typer.Option(
            "--match",
            help="What was tested: provider and type, and every attribute that has to be the "
            "same, such as instance_class=db.m6g.large. Repeat for each.",
            metavar="KEY=VALUE",
        ),
    ],
    out: Annotated[
        Path,
        typer.Option(
            "--out",
            help="YAML file to add the figures to, in the directory you give to --benchmarks.",
            dir_okay=False,
        ),
    ],
    day: Annotated[
        datetime | None,
        typer.Option("--date", help="Day of the test; today when left out.", formats=["%Y-%m-%d"]),
    ] = None,
) -> None:
    """Add what a load test measured to your own benchmarks."""
    tested = _tested(match)
    try:
        text = results.read_text(encoding="utf-8")
        kept = load_entries(out.read_text(encoding="utf-8"), str(out)) if out.exists() else []
        found = IMPORTERS[tool.value](text, tested, (day or datetime.now(UTC)).date())
    except UnicodeDecodeError:
        raise _fail(f"{results} is not a text file") from None
    except (BenchmarkImportError, BenchmarkLoadError, OSError) as exc:
        raise _fail(str(exc)) from None
    new = {e.id for e in found}
    entries = [*(e for e in kept if e.id not in new), *found]
    rows = [e.model_dump(mode="json", exclude_none=True) for e in entries]
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(yaml.safe_dump(rows, sort_keys=False, allow_unicode=True), encoding="utf-8")
    except OSError as exc:
        raise _fail(f"cannot write {out}: {exc.strerror}") from None
    for entry in found:
        typer.echo(f"{entry.dimension.value}: {entry.capacity:,.15g} {entry.unit}")
    typer.echo(f"wrote {out}: {len(found)} new, {len(entries)} in all")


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
    issues = library_issues(entries, shipped=directory is None)
    for where, message in issues:
        typer.echo(f"{where}: {message}", err=True)
    if issues:
        typer.echo(f"{len(issues)} problem(s) found", err=True)
        raise typer.Exit(code=1)
    typer.echo(
        f"benchmark library is valid: {len(entries)} {'entry' if len(entries) == 1 else 'entries'}"
    )
    if write_sources is not None:
        write_sources.write_text(sources_markdown(entries), encoding="utf-8")
        typer.echo(f"wrote {write_sources}")
