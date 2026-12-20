"""``stackweight prices``: build and check price snapshot files.

``fetch`` reads a provider's public price list over HTTPS and writes a snapshot file;
``import`` builds a snapshot from a JSON Lines file of price rows; ``verify`` checks
snapshot files and describes them. ``stackweight estimate --prices`` reads the snapshots.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from enum import StrEnum
from itertools import chain
from pathlib import Path
from typing import Annotated, Final

import httpx
import typer

from stackweight.pricing.errors import PricingError
from stackweight.pricing.fetchers.aws import AwsBulkFetcher
from stackweight.pricing.fetchers.azure import AzureRetailFetcher
from stackweight.pricing.fetchers.base import PriceFetcher, PriceRow, build_client
from stackweight.pricing.fetchers.gcp import GcpCatalogFetcher
from stackweight.pricing.snapshot_file import (
    SnapshotHeader,
    read_row_lines,
    read_snapshot,
    write_snapshot,
)
from stackweight.pricing.snapshot_source import snapshot_id

prices_app = typer.Typer(help="Fetch, import and check price snapshot files.", no_args_is_help=True)

EXIT_ERROR: Final = 1
GCP_KEY_ENV: Final = "GCP_PRICING_API_KEY"
SOURCES: Final = {
    "aws": "aws-bulk-api",
    "azure": "azure-retail-prices-api",
    "gcp": "gcp-cloud-billing-catalog-api",
}


class Provider(StrEnum):
    """Providers with a price fetcher."""

    AWS = "aws"
    AZURE = "azure"
    GCP = "gcp"


OutFile = Annotated[
    Path, typer.Option("--out", help="Snapshot file to write, usually ending in .jsonl.gz.")
]


def _fail(message: str) -> typer.Exit:
    typer.echo(f"error: {message}", err=True)
    return typer.Exit(code=EXIT_ERROR)


def make_fetcher(provider: str, client: httpx.Client) -> PriceFetcher:
    """Return the fetcher for ``provider``, reading the GCP key from the environment.

    Raises:
        FetchError: For GCP when ``GCP_PRICING_API_KEY`` is not set.
    """
    if provider == Provider.AWS:
        return AwsBulkFetcher(client)
    if provider == Provider.AZURE:
        return AzureRetailFetcher(client)
    return GcpCatalogFetcher(client, os.environ.get(GCP_KEY_ENV, ""))


def _write(rows: Iterator[PriceRow], out: Path, provider: str, source: str) -> SnapshotHeader:
    try:
        header = write_snapshot(rows, out, provider=provider, source=source)
    except PricingError as exc:
        raise _fail(str(exc)) from None
    except OSError as exc:
        raise _fail(f"cannot write {out}: {exc.strerror}") from None
    if header.row_count == 0:
        out.unlink(missing_ok=True)
        raise _fail("no prices found for the services and regions given; nothing written")
    return header


@prices_app.command("fetch")
def fetch_cmd(
    provider: Annotated[Provider, typer.Argument(help="aws, azure or gcp.")],
    out: OutFile,
    service: Annotated[
        list[str],
        typer.Option(
            "--service",
            help="Service to fetch, as the provider names it (AmazonEC2, Virtual Machines, "
            "Compute Engine). Repeat for several.",
        ),
    ],
    region: Annotated[
        list[str] | None,
        typer.Option("--region", help="Region to keep; every region when not given. Repeat."),
    ] = None,
) -> None:
    """Fetch public list prices over HTTPS and write them to a snapshot file.

    GCP needs an API key in the GCP_PRICING_API_KEY environment variable.
    """
    try:
        with build_client() as client:
            fetcher = make_fetcher(provider.value, client)
            rows = fetcher.fetch(set(service), set(region) if region else None)
            header = _write(rows, out, provider.value, SOURCES[provider.value])
    except PricingError as exc:
        raise _fail(str(exc)) from None
    typer.echo(f"wrote {out}: {header.row_count} {provider.value} price rows")


@prices_app.command("import")
def import_cmd(
    rows: Annotated[
        Path,
        typer.Argument(
            help="JSON Lines file of price rows, one provider only.", exists=True, dir_okay=False
        ),
    ],
    out: OutFile,
    source: Annotated[
        str | None,
        typer.Option("--source", help="Where the prices came from, kept in the header."),
    ] = None,
) -> None:
    """Build a snapshot file from a JSON Lines file of price rows."""
    try:
        lines = read_row_lines(rows)
        first = next(lines, None)
        if first is None:
            raise _fail(f"{rows.name} holds no price rows")
        header = _write(
            chain([first], lines), out, first.provider, source or f"imported from {rows.name}"
        )
    except PricingError as exc:
        raise _fail(str(exc)) from None
    typer.echo(f"wrote {out}: {header.row_count} {header.provider} price rows")


@prices_app.command("verify")
def verify_cmd(
    files: Annotated[
        list[Path],
        typer.Argument(help="Snapshot files to check.", exists=True, dir_okay=False),
    ],
) -> None:
    """Check snapshot files against their headers and describe what they hold."""
    failed = False
    for path in files:
        try:
            header, rows = read_snapshot(path)
            services: set[str] = set()
            regions: set[str] = set()
            for row in rows:
                services.add(row.service)
                regions.add(row.region)
        except PricingError as exc:
            typer.echo(f"error: {exc}", err=True)
            failed = True
            continue
        typer.echo(
            f"{path}: provider {header.provider}, {header.row_count} rows, "
            f"source {header.source!r}, created {header.created_at.isoformat()}, "
            f"id {snapshot_id(header)}\n"
            f"  services: {', '.join(sorted(services))}\n"
            f"  regions: {', '.join(sorted(regions))}"
        )
    if failed:
        raise typer.Exit(code=EXIT_ERROR)
