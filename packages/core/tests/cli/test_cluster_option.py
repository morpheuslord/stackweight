"""``--cluster`` says what manifests run on."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from support.kubernetes import SHOP, snapshot
from typer.testing import CliRunner

from stackweight.cli.app import app
from stackweight.cli.parse_cmd import parse_clusters
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack

_COLOUR = re.compile(r"\x1b\[[0-9;]*m")


def run(*args: str) -> tuple[int, str, str]:
    # A CI runner gets coloured messages, whatever the output is written to.
    result = CliRunner().invoke(app, [*args])
    return result.exit_code, result.stdout, _COLOUR.sub("", result.stderr)


def test_estimate_shows_nodes_and_shares(tmp_path: Path) -> None:
    code, out, _ = run(
        "estimate",
        str(SHOP / "manifests"),
        "--prices",
        str(snapshot(tmp_path)),
        "--cluster",
        "cloud=aws,region=ap-south-1,node_type=m7i.large,max_nodes=10",
    )
    assert code == 0
    assert "NODE POOL" in out
    assert "m7i.large" in out
    assert "Not asked for by any workload" in out


@pytest.mark.parametrize(
    ("given", "said"),
    [
        ("cloud=oracle", "--cluster cloud"),
        ("size=9", "--cluster has no setting size"),
        ("nodes=0", "--cluster nodes"),
        ("cloud", "cloud"),
    ],
)
def test_wrong_settings_are_named(given: str, said: str) -> None:
    code, _, err = run("parse", str(SHOP / "manifests"), "--out", "x.json", "--cluster", given)
    assert code == 2
    assert said in " ".join(err.replace("│", " ").split())


def test_each_directory_can_have_its_own_cluster() -> None:
    found = parse_clusters(
        ["cloud=aws,region=eu-west-1", "overlays/prod/:cloud=gcp", "x:cluster=module.a.b:c"]
    )
    assert {k: v.cloud for k, v in found.items()} == {"": "aws", "overlays/prod": "gcp", "x": None}
    assert found["x"].cluster == "module.a.b:c"


def test_the_only_folder_of_objects_can_be_named(tmp_path: Path) -> None:
    (tmp_path / "k8s").mkdir()
    (tmp_path / "k8s" / "web.yaml").write_text(
        "apiVersion: apps/v1\nkind: Deployment\nmetadata: {name: web}\nspec:\n  template:\n"
        "    spec:\n      containers: [{name: web, image: web, resources: {requests: {cpu: 1}}}]\n"
    )
    options = ParseOptions(clusters=parse_clusters(["k8s:service=gke,region=europe-west1"]))
    cluster = parse_stack(tmp_path, options).resource("kubernetes.kubernetes_cluster.cluster")
    assert cluster.attributes["service"].value == "gke"
    assert cluster.attributes["region"].value == "europe-west1"
