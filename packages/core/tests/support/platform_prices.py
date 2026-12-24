"""Prices read from the copied pricing pages in ``fixtures/price_pages``."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from functools import lru_cache
from pathlib import Path

import httpx

from stackweight.catalog import Catalog
from stackweight.pricing.fetchers import PageFetcher, PriceRow
from stackweight.pricing.fetchers.base import PoliteHttp
from stackweight.pricing.snapshot_file import SnapshotHeader, read_snapshot, write_snapshot
from stackweight.pricing.snapshot_source import SnapshotPriceSource
from stackweight.providers import PLATFORMS

PAGES = Path(__file__).parent.parent / "fixtures" / "price_pages"
PAGE_PROVIDERS = tuple(p.name for p in PLATFORMS.values() if p.prices == "pages")


def page_http(replaced: Mapping[str, str] | None = None) -> PoliteHttp:
    """Return an HTTP client that answers with the copied pages; ``replaced`` wins by URL."""
    files = json.loads((PAGES / "pages.json").read_text(encoding="utf-8"))

    def answer(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if replaced and url in replaced:
            return httpx.Response(200, text=replaced[url])
        if url not in files:
            return httpx.Response(404)
        return httpx.Response(200, text=(PAGES / files[url]).read_text(encoding="utf-8"))

    client = httpx.Client(transport=httpx.MockTransport(answer))
    return PoliteHttp(client, rate_limit_per_s=1000, max_retries=0, sleep=lambda _: None)


def page_fetcher(provider: str, replaced: Mapping[str, str] | None = None) -> PageFetcher:
    """Return a fetcher for ``provider`` over the copied pages."""
    pages = catalog().price_pages(provider)
    return PageFetcher(provider, pages, httpx.Client(), http=page_http(replaced))


@lru_cache
def catalog() -> Catalog:
    """Return the built-in catalog, loaded once."""
    return Catalog.load_builtin()


@lru_cache
def platform_rows() -> tuple[PriceRow, ...]:
    """Return every price on the copied pages, for the regions that have a copy."""
    rows: list[PriceRow] = []
    for provider in PAGE_PROVIDERS:
        services = {p.service for p in catalog().price_pages(provider)}
        rows.extend(page_fetcher(provider).fetch(services, {"iad1", "bom1"}))
    return tuple(rows)


def price_source(tmp_path: Path, extra: Iterable[PriceRow] = ()) -> SnapshotPriceSource:
    """Return a price source over the copied pages and ``extra`` rows."""
    by_provider: dict[str, list[PriceRow]] = {}
    for row in (*platform_rows(), *extra):
        by_provider.setdefault(row.provider, []).append(row)
    headers: dict[str, SnapshotHeader] = {}
    rows: list[PriceRow] = []
    for provider, found in by_provider.items():
        path = tmp_path / f"{provider}.jsonl.gz"
        write_snapshot(iter(found), path, provider=provider, source="test")
        headers[provider], _ = read_snapshot(path)
        rows.extend(found)
    return SnapshotPriceSource(headers, rows)
