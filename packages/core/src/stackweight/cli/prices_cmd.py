"""``stackweight prices``: build and check price snapshot files.

``fetch`` reads a provider's public price list or pricing pages over HTTPS and writes a
snapshot file; ``check`` compares a snapshot with figures read from the providers' pricing
pages; ``check-pages`` reads every pricing page and lists what it could not find;
``import`` builds a snapshot from a JSON Lines file of price rows; ``verify`` checks
snapshot files and describes them. ``stackweight estimate --prices`` reads the snapshots.
"""

from __future__ import annotations

import difflib
import os
import time
from collections import Counter
from collections.abc import Iterator
from enum import StrEnum
from itertools import chain
from pathlib import Path
from typing import Annotated, Final

import httpx
import typer

from stackweight.catalog import Catalog
from stackweight.estimate.page_check import STATES, CaseError, check_case, read_cases
from stackweight.graph.distance import known_regions
from stackweight.pricing.errors import PricingError
from stackweight.pricing.fetchers.aws import AwsBulkFetcher
from stackweight.pricing.fetchers.azure import AzureRetailFetcher
from stackweight.pricing.fetchers.base import (
    PartFetcher,
    PoliteHttp,
    PriceFetcher,
    PriceRow,
    build_client,
)
from stackweight.pricing.fetchers.careful import CarefulPull
from stackweight.pricing.fetchers.gcp import GcpCatalogFetcher
from stackweight.pricing.fetchers.pages import PageFetcher
from stackweight.pricing.snapshot_file import (
    SnapshotHeader,
    read_row_lines,
    read_snapshot,
    write_snapshot,
)
from stackweight.pricing.snapshot_source import SnapshotPriceSource, snapshot_id
from stackweight.providers import PLATFORMS, provider_label

prices_app = typer.Typer(help="Fetch, import and check price snapshot files.", no_args_is_help=True)

EXIT_ERROR: Final = 1
GCP_KEY_ENV: Final = "GCP_PRICING_API_KEY"
SOURCES: Final = {
    "aws": "aws-bulk-api",
    "azure": "azure-retail-prices-api",
    "gcp": "gcp-cloud-billing-catalog-api",
}


PAGES_SOURCE: Final = "published-pricing-pages"
PAGE_PROVIDERS: Final = tuple(p.name for p in PLATFORMS.values() if p.prices == "pages")
"""Platforms whose prices are read from their published pages."""


class Provider(StrEnum):
    """Providers with a price fetcher."""

    AWS = "aws"
    AZURE = "azure"
    GCP = "gcp"
    CLOUDFLARE = "cloudflare"
    VERCEL = "vercel"
    NETLIFY = "netlify"
    SUPABASE = "supabase"
    NEON = "neon"
    MONGODBATLAS = "mongodbatlas"
    UPSTASH = "upstash"
    TWINGATE = "twingate"
    TAILSCALE = "tailscale"


OutFile = Annotated[
    Path, typer.Option("--out", help="Snapshot file to write, usually ending in .jsonl.gz.")
]


def _fail(message: str) -> typer.Exit:
    typer.echo(f"error: {message}", err=True)
    return typer.Exit(code=EXIT_ERROR)


def _tell(message: str) -> None:
    typer.echo(message, err=True)


def make_fetcher(provider: str, client: httpx.Client) -> PriceFetcher:
    """Return the fetcher for ``provider``, reading the GCP key from the environment.

    Raises:
        FetchError: For GCP when ``GCP_PRICING_API_KEY`` is not set.
    """
    http = PoliteHttp(client, on_pause=_tell)
    if provider == Provider.AWS:
        return AwsBulkFetcher(client, http=http)
    if provider == Provider.AZURE:
        return AzureRetailFetcher(client, http=http)
    if provider == Provider.GCP:
        return GcpCatalogFetcher(client, os.environ.get(GCP_KEY_ENV, ""), http=http)
    return PageFetcher(provider, Catalog.load_builtin().price_pages(provider), client)


def _wait(seconds: float) -> None:
    _tell(f"asking again in {seconds:.0f} seconds for what could not be read")
    time.sleep(seconds)


def _told_when_nothing(pull: CarefulPull) -> Iterator[PriceRow]:
    """Pass the rows on; say why at the end when there is none and something failed.

    Raises:
        PricingError: No row came, and a service could not be read.
    """
    got = False
    for row in pull:
        got = True
        yield row
    failed = [o.error for o in pull.outcomes if o.state == "failed" and o.error]
    if failed and not got:
        raise PricingError("; ".join(failed[:3]))


def _unread(pull: CarefulPull | None, fetcher: PriceFetcher) -> list[str]:
    """Say what the price file lacks, one sentence each."""
    if pull is None:
        return list(getattr(fetcher, "problems", ()))
    read = {o.service for o in pull.outcomes if o.state == "read"}
    out = []
    for outcome in pull.outcomes:
        place = f" in {outcome.region}" if outcome.region else ""
        if outcome.state == "failed":
            out.append(f"{outcome.service}{place} is not in the file: {outcome.error}")
    empty = {o.service for o in pull.outcomes if o.state == "empty"} - read
    return out + [f"the price list has no prices of {name}" for name in sorted(empty)]


def _in_regions(rows: Iterator[PriceRow], provider: str, asked: set[str]) -> Iterator[PriceRow]:
    """Pass the rows on, and stop at the end when a region that was asked for is misspelt.

    Some prices hold outside any region and are read whatever was asked, so there are rows for a
    region that does not exist as well.

    Raises:
        PricingError: A region has no prices and is none that this version knows.
    """
    seen: set[str] = set()
    for row in rows:
        seen.add(row.region)
        yield row
    known = known_regions(provider)
    for region in sorted(asked - seen) if seen and known else ():
        if region in known:
            typer.echo(f"warning: these services have no prices of their own in {region}", err=True)
            continue
        close = difflib.get_close_matches(region.lower(), known, n=1)
        hint = f"; did you mean {close[0]}?" if close else ""
        raise PricingError(f"{provider} has no prices in a region called {region}{hint}")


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
    provider: Annotated[Provider, typer.Argument(help="A platform with published prices.")],
    out: OutFile,
    service: Annotated[
        list[str] | None,
        typer.Option(
            "--service",
            help="Service to fetch, as the provider names it (AmazonEC2, Virtual Machines, "
            "Compute Engine). Repeat for several. Needed for aws, azure and gcp; every "
            "service of the other platforms is read when not given.",
        ),
    ] = None,
    region: Annotated[
        list[str] | None,
        typer.Option("--region", help="Region to keep; every region when not given. Repeat."),
    ] = None,
) -> None:
    """Fetch public list prices over HTTPS and write them to a snapshot file.

    GCP needs an API key in the GCP_PRICING_API_KEY environment variable. A service that cannot
    be read is asked for again after the others. If it still fails, the file holds the rest, the
    command names what is missing, and it ends with an error.
    """
    name = provider.value
    services = set(service or ())
    if not services:
        if name not in PAGE_PROVIDERS:
            msg = f"name at least one --service to fetch from {name}"
            raise typer.BadParameter(msg)
        services = {p.service for p in Catalog.load_builtin().price_pages(name)}
    try:
        with build_client() as client:
            fetcher = make_fetcher(name, client)
            wanted = set(region) if region else None
            pull = None
            if isinstance(fetcher, PartFetcher):
                pull = CarefulPull(fetcher, services, wanted, sleep=_wait)
                rows = _told_when_nothing(pull)
            else:
                rows = fetcher.fetch(services, wanted)
            if region:
                rows = _in_regions(rows, name, set(region))
            header = _write(rows, out, name, SOURCES.get(name, PAGES_SOURCE))
    except PricingError as exc:
        raise _fail(str(exc)) from None
    for problem in _unread(pull, fetcher):
        _tell(f"warning: {problem}")
    typer.echo(f"wrote {out}: {header.row_count} {provider.value} price rows")
    if pull is not None and any(o.state == "failed" for o in pull.outcomes):
        raise _fail("the file is not complete; fetch again to get the rest")


@prices_app.command("check-pages")
def check_pages_cmd(
    provider: Annotated[
        list[Provider] | None,
        typer.Argument(help="Platforms to check; every one with published pages by default."),
    ] = None,
) -> None:
    """Read every published pricing page and list each price that could not be found.

    A provider that rewrites its page breaks the recipe for a price, and costs that need it
    then show as unknown. This finds out before a scheduled pull does.
    """
    chosen = [p.value for p in provider] if provider else list(PAGE_PROVIDERS)
    catalog = Catalog.load_builtin()
    failed = False
    with build_client() as client:
        for name in chosen:
            pages = catalog.price_pages(name)
            fetcher = PageFetcher(name, pages, client)
            problems: list[str] = []
            count = 0
            try:
                count = sum(1 for _ in fetcher.fetch({p.service for p in pages}, None))
            except PricingError as exc:
                problems.append(str(exc))
            problems.extend(fetcher.problems)
            typer.echo(f"{provider_label(name)}: {count} prices read, {len(problems)} not found")
            for problem in problems:
                typer.echo(f"  {problem}")
            failed = failed or bool(problems) or count == 0
    if failed:
        raise typer.Exit(code=EXIT_ERROR)


@prices_app.command("check")
def check_cmd(
    cases: Annotated[
        list[Path],
        typer.Argument(
            help="YAML files of figures read from pricing pages.", exists=True, dir_okay=False
        ),
    ],
    prices: Annotated[
        list[Path],
        typer.Option(
            "--prices",
            help="Price snapshot file, one per provider. Repeat.",
            exists=True,
            dir_okay=False,
        ),
    ],
    show_all: Annotated[
        bool, typer.Option("--all", help="List the figures that agree as well.")
    ] = False,
) -> None:
    """Compare what a price file gives with the figures on the providers' pricing pages.

    Each case is a small stack, what its page says it costs, the page's address and the day
    somebody read it. The repository keeps its cases in packages/core/tests/realism/cases. A
    difference means a price that was picked wrongly, or a page that has changed since.
    """
    catalog = Catalog.load_builtin()
    counts: Counter[str] = Counter()
    try:
        source = SnapshotPriceSource.load(prices)
        read = [case for path in cases for case in read_cases(path)]
    except (PricingError, CaseError) as exc:
        raise _fail(str(exc)) from None
    for case in read:
        done = check_case(case, catalog, source)
        counts[done.state] += 1
        if done.state in {"same", "skipped"} and not show_all:
            continue
        typer.echo(f"{case.id}: {done.state} ({case.source}, read {case.read})")
        for figure in done.figures:
            if show_all or not figure.same:
                typer.echo(f"  {figure.name}: page {figure.page:f}, estimate {figure.ours:f}")
        if done.why:
            typer.echo(f"  {done.why}")
    told = ", ".join(f"{counts[state]} {state}" for state in STATES if counts[state])
    typer.echo(f"{len(read)} cases: {told or 'nothing to compare'}")
    if counts["differs"] or counts["no price"]:
        raise typer.Exit(code=EXIT_ERROR)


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
