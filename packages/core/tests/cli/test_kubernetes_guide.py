"""The commands and tables of docs/getting-started/kubernetes.md give what the guide shows.

The guide was written with the whole price list; the test rows are the same prices.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from support.kubernetes import FIXTURES, SHOP, STACKS, snapshot
from typer.testing import CliRunner

from stackweight.cli.app import app

GUIDE = Path(__file__).parents[4] / "docs" / "getting-started" / "kubernetes.md"
DEFINITIONS = FIXTURES / "definitions" / "kubernetes_shop.yaml"


@pytest.fixture(scope="module")
def guide() -> str:
    return GUIDE.read_text(encoding="utf-8")


def shown(guide: str, start: str) -> list[str]:
    """Return the lines of the text block that begins with ``start``."""
    blocks = re.findall(r"```text\n(.*?)```", guide, re.DOTALL)
    (block,) = [b for b in blocks if b.lstrip().startswith(start)]
    return [line for line in block.splitlines() if line.strip()]


def fenced(guide: str, start: str) -> str:
    """Return the YAML block that begins with ``start``."""
    (block,) = [
        b for b in re.findall(r"```yaml\n(.*?)```", guide, re.DOTALL) if b.startswith(start)
    ]
    return str(block)


def run(*arguments: str | Path) -> str:
    done = CliRunner().invoke(app, [str(a) for a in arguments], env={"COLUMNS": "200"})
    assert done.exit_code == 0, done.output
    return done.stdout


def test_the_cluster_table(guide: str, tmp_path: Path) -> None:
    printed = run("estimate", SHOP, "--prices", snapshot(tmp_path)).splitlines()
    for line in shown(guide, "Cluster "):
        assert line in printed


def test_what_breaks_first(guide: str, tmp_path: Path) -> None:
    prices = snapshot(tmp_path)
    printed = run("evaluate", SHOP, "--prices", prices, "--definitions", DEFINITIONS).splitlines()
    for line in shown(guide, "Bottlenecks "):
        assert line in printed


def test_the_action_is_the_fixtures_own(guide: str) -> None:
    text = DEFINITIONS.read_text(encoding="utf-8")
    assert fenced(guide, "actions:") in text


def test_the_scenario_fills_in_the_cluster(guide: str, tmp_path: Path) -> None:
    scenario = tmp_path / "scenario.yaml"
    scenario.write_text(fenced(guide, "name: three large nodes"), encoding="utf-8")
    printed = run(
        *("evaluate", SHOP / "manifests", "--prices", snapshot(tmp_path)),
        *("--definitions", DEFINITIONS, "--scenario", scenario),
    )
    for line in shown(guide, "kubernetes.kubernetes_deployment.shop/web: 5 pods"):
        assert line in printed.splitlines()


def test_usage_given_by_hand(guide: str, tmp_path: Path) -> None:
    usage = tmp_path / "usage.yaml"
    usage.write_text(fenced(guide, "kubernetes.kubernetes_deployment.shop/web:"), encoding="utf-8")
    printed = run("estimate", SHOP, "--prices", snapshot(tmp_path), "--usage", usage)
    assert re.search(r"deployment\.shop/web +12 ", printed)
    assert "give run_minutes" not in printed


def test_an_overlay_and_a_chart_with_a_cluster(tmp_path: Path) -> None:
    prices = snapshot(tmp_path)
    place = "region=ap-south-1,node_type=m7i.large"
    overlay = STACKS / "clouds" / "overlays" / "eks"
    assert "m7i.large" in run("estimate", overlay, "--prices", prices, "--cluster", place)
    printed = run(
        *("estimate", STACKS / "chart", "--prices", prices, "--cluster", f"cloud=aws,{place}"),
        *("--var-file", "values-prod.yaml", "--var", "services.frontend.autoscaling.min=8"),
    )
    assert re.search(r"store-frontend +8 ", printed)


def test_nothing_priced_is_not_a_total_of_zero(tmp_path: Path) -> None:
    printed = run("estimate", STACKS / "clouds" / "base", "--prices", snapshot(tmp_path))
    assert "Total: not known" in printed
    assert "0.00" not in printed


def test_a_day_names_the_slow_part_and_only_what_has_to_change(guide: str, tmp_path: Path) -> None:
    """The memory of ``web`` and the connections fill up because ``catalogue`` is slow."""
    printed = run(
        *("load", SHOP, "--prices", snapshot(tmp_path), "--definitions", DEFINITIONS),
        *("--profile", "day:peak=2"),
    ).splitlines()
    for line in shown(guide, "...\nBreaks first:"):
        assert line == "..." or line in printed
    start = printed.index("What holds together, at the same cost per month:") + 1
    steps = printed[start : printed.index("", start)]
    assert len(steps) == 1 and "shop/catalogue: run 6 instances instead of 2" in steps[0]
