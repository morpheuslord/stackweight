"""A Kustomize overlay named by its own directory is read with the bases beside it."""

from __future__ import annotations

from pathlib import Path

import pytest
from support.kubernetes import STACKS, snapshot
from typer.testing import CliRunner

from stackweight.cli.app import app
from stackweight.cli.parse_cmd import parse_path
from stackweight.ingest.overlays import overlay_with_bases
from stackweight.parsers.base import ParseOptions

CLOUDS = STACKS / "clouds"


def write(root: Path, files: dict[str, str]) -> Path:
    for name, text in files.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text, encoding="utf-8")
    return root


def test_the_overlay_alone_is_read_with_its_base() -> None:
    found = overlay_with_bases(CLOUDS / "overlays" / "eks")
    assert found is not None
    base, inventory = found
    assert base == CLOUDS.resolve()
    assert inventory.roots == {"kubernetes": [Path("overlays/eks")]}
    stack = parse_path(CLOUDS / "overlays" / "eks", ParseOptions())
    addresses = {r.address for r in stack.resources}
    assert "kubernetes.kubernetes_deployment.store/checkout" in addresses
    assert "kubernetes.kubernetes_ingress.store/store" in addresses
    assert not any("overlays/" in a or a.startswith("terraform") for a in addresses)


@pytest.mark.parametrize(
    "files",
    [
        {"web.yaml": "apiVersion: v1\nkind: Service\nmetadata: {name: a}\n"},
        {"kustomization.yaml": "resources: [web.yaml, sub]\n", "sub/kustomization.yaml": "{}"},
        {"kustomization.yaml": "resources: [../nowhere, 'https://example.com/base']\n"},
        {"kustomization.yaml": "[broken"},
        {"kustomization.yaml": "resources: [../../../../../../../../../../../../../../etc]\n"},
        {"kustomization.yaml": "resources: [../other]\n", "main.tf": 'provider "aws" {}\n'},
    ],
)
def test_any_other_directory_is_read_as_it_is(tmp_path: Path, files: dict[str, str]) -> None:
    write(tmp_path, {"other/kustomization.yaml": "{}"})
    assert overlay_with_bases(write(tmp_path / "here", files)) is None


def test_overlays_that_use_each_other_end(tmp_path: Path) -> None:
    root = write(
        tmp_path,
        {
            "a/kustomization.yaml": "resources: [../b]\n",
            "b/kustomization.yaml": "resources: [../a]\n",
        },
    )
    found = overlay_with_bases(root / "a")
    assert found is not None
    assert found[0] == root.resolve()


def test_estimate_says_what_is_left_out(tmp_path: Path) -> None:
    write(tmp_path, {"kustomization.yaml": "resources: ['https://example.com/base', web.yaml]\n"})
    write(tmp_path, {"web.yaml": "apiVersion: v1\nkind: Pod\nmetadata: {name: a}\nspec: {}\n"})
    prices = snapshot(tmp_path)
    ran = CliRunner().invoke(app, ["estimate", str(tmp_path), "--prices", str(prices)])
    assert "kustomization.yaml:1: resource https://example.com/base is not in the stack" in (
        ran.stderr
    )
