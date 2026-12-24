"""``stackweight prices check-pages`` and ``fetch`` for platforms priced from their pages."""

from __future__ import annotations

from pathlib import Path

import pytest
from support.platform_prices import page_http
from typer.testing import CliRunner

import stackweight.pricing.fetchers.pages as pages_module
from stackweight.cli.app import app
from stackweight.pricing.fetchers.base import PoliteHttp
from stackweight.pricing.snapshot_file import read_snapshot

UPSTASH = "https://upstash.com/pricing/redis.md"


def _serve(monkeypatch: pytest.MonkeyPatch, replaced: dict[str, str] | None = None) -> None:
    http = page_http(replaced)

    def build(*_: object, **__: object) -> PoliteHttp:
        return http

    monkeypatch.setattr(pages_module, "PoliteHttp", build)


def test_every_page_still_holds_its_prices(monkeypatch: pytest.MonkeyPatch) -> None:
    _serve(monkeypatch)
    result = CliRunner().invoke(app, ["prices", "check-pages", "upstash", "netlify"])
    assert result.exit_code == 0, result.output
    assert "Upstash: 17 prices read, 0 not found" in result.output


def test_a_changed_page_fails_the_check(monkeypatch: pytest.MonkeyPatch) -> None:
    _serve(monkeypatch, {UPSTASH: "# Pricing\n"})
    result = CliRunner().invoke(app, ["prices", "check-pages", "upstash"])
    assert result.exit_code == 1
    assert "no longer" in result.output


def test_fetch_writes_a_snapshot_from_the_pages(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    _serve(monkeypatch)
    out = tmp_path / "upstash.jsonl.gz"
    result = CliRunner().invoke(app, ["prices", "fetch", "upstash", "--out", str(out)])
    assert result.exit_code == 0, result.output
    header, rows = read_snapshot(out)
    assert header.provider == "upstash"
    assert len(list(rows)) == 17
