"""The guides on deployments, comparing and the request flow show what the commands print."""

from __future__ import annotations

import re
import shutil
from pathlib import Path

import pytest
from support.fixture_snapshot import PHOTO_SHOP, photo_shop_snapshots
from typer.testing import CliRunner

from stackweight.cli.app import app

GUIDES = Path(__file__).parents[4] / "docs" / "getting-started"
LOAD = str(PHOTO_SHOP / "load.yaml")


def blocks(guide: str, language: str = "text") -> list[str]:
    text = (GUIDES / guide).read_text(encoding="utf-8")
    return re.findall(rf"```{language}\n(.*?)\n```", text, re.DOTALL)


@pytest.fixture(scope="module")
def prices(tmp_path_factory: pytest.TempPathFactory) -> list[str]:
    files = photo_shop_snapshots(tmp_path_factory.mktemp("prices"))
    return [text for path in files for text in ("--prices", str(path))]


@pytest.fixture(scope="module")
def after(tmp_path_factory: pytest.TempPathFactory) -> str:
    """The second version, made as the guide makes it."""
    root = tmp_path_factory.mktemp("guide") / "after"
    shutil.copytree(PHOTO_SHOP, root)
    for name, old, new in (
        ("infra", "count         = 2", "count         = 3"),
        ("photos", "= 1024", "= 2048"),
    ):
        path = root / name / "main.tf"
        path.write_text(path.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")
    return str(root)


def shown(*args: str) -> str:
    done = CliRunner().invoke(app, list(args))
    assert done.exit_code == 0, done.output
    return done.stdout.strip("\n")


def test_deployments(prices: list[str]) -> None:
    out = shown("evaluate", str(PHOTO_SHOP), *prices, "--definitions", LOAD, "--copy", "staging")
    assert out.startswith(blocks("deployments.md")[0].removesuffix("..."))


def test_compare(prices: list[str], after: str) -> None:
    given = ["compare", str(PHOTO_SHOP), after, *prices, "--load", LOAD, "--copy", "staging"]
    assert shown(*given) == blocks("compare.md")[0]
    assert shown(*given, "--format", "markdown") == blocks("compare.md", "markdown")[0]


def test_request_flow(prices: list[str]) -> None:
    given = ["load", str(PHOTO_SHOP), *prices, "--definitions", LOAD, "--copy", "staging"]
    out = shown(*given, "--follow", "share_photo")
    first, more, *_ = blocks("request-flow.md")
    assert out == first
    grown = shown(*given, "--follow", "share_photo", "--times", "40").splitlines()
    head, *rest = more.splitlines()
    assert head == grown[0]
    assert all(line in grown for line in rest if line != "...")
