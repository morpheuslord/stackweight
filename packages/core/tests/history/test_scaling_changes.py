"""How a comparison tells that a part scales in another way."""

from __future__ import annotations

from functools import cache
from pathlib import Path
from shutil import copytree

import pytest
from support.realism import catalog, official_prices

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.cli.compare_table import render_change
from stackweight.history.explain import explain
from stackweight.history.markdown import change_markdown
from stackweight.history.model import Change
from stackweight.history.scaling import scaling_sentence
from stackweight.history.version import Version
from stackweight.load.definitions import compile_definitions
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.scenario.evaluator import Evaluator
from stackweight.scenario.model import Scenario

SHOP = Path(__file__).parent.parent / "fixtures" / "systems" / "scaling_shop"
API = "aws_autoscaling_group.api"
EACH = 0.096 * 730 + 0.08 * 8
"""An m5.large for a month, with a gp3 root volume of 8 GB."""


@cache
def evaluator() -> Evaluator:
    return Evaluator(catalog(), official_prices(), LibraryBenchmarks.load_builtin())


def edited(folder: Path, *edits: tuple[str, str]) -> Change:
    """Compare the shop with one in which some text differs."""
    copytree(SHOP, folder / "shop")
    main = folder / "shop" / "infra" / "main.tf"
    variables = folder / "shop" / "infra" / "variables.tf"
    for old, new in edits:
        for file in (main, variables):
            file.write_text(file.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")
    load = compile_definitions((SHOP / "load.yaml").read_text(encoding="utf-8"))
    sides = [
        Version(parse_stack(f, ParseOptions()), load, Scenario(name="day"), evaluator())
        for f in (SHOP, folder / "shop")
    ]
    return explain(sides[0], sides[1])


def test_more_instances_at_most_say_what_they_may_cost(tmp_path: Path) -> None:
    change = edited(tmp_path, ("default = 8", "default = 12"))
    (found,) = change.scaling
    assert found.address == API
    assert found.text == "most 8 to 12 instances"
    assert float(found.usd_at_most or 0) == pytest.approx(4 * EACH, abs=0.05)
    said = f"api: most 8 to 12 instances: up to ${4 * EACH:.0f} more a month at the peak"
    assert scaling_sentence(found) == said
    assert f"**Scaling.** {said}" in change_markdown(change)
    assert said in render_change(change)


def test_a_new_target_and_a_schedule_that_goes_are_told(tmp_path: Path) -> None:
    change = edited(
        tmp_path, ("target_value = 55", "target_value = 70"), ('"0 7 * * *"', '"0 6 * * *"')
    )
    (found,) = change.scaling
    assert "changes with CPU over 70%, was CPU over 55%" in found.text
    assert "every day at 06:00 UTC: at least 4, sets 4, was every day at 07:00 UTC" in found.text
    assert not found.usd_at_most


def test_a_group_that_stops_to_scale_is_told(tmp_path: Path) -> None:
    name = 'resource "aws_appautoscaling_target" "images"'
    change = edited(tmp_path, (name, 'data "aws_appautoscaling_target" "images"'))
    found = next(c for c in change.scaling if c.address == "aws_ecs_service.images")
    assert found.after is None
    assert found.text == "does not scale any more, was 1 to 10 tasks"


def test_other_edits_say_nothing_about_scaling(tmp_path: Path) -> None:
    change = edited(tmp_path, ("memory_size                    = 512", "memory_size = 1024"))
    assert change.scaling == []
    assert "Scaling" not in change_markdown(change)
