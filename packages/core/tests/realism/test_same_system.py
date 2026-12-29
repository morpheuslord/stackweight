"""The same system costs the same, however it is written and however it got there.

The realistic shop in four formats, an Azure site in three and a store on Kubernetes next to
plain Terraform must reach one total, to the last digit. So must one folder with everything in
it, the same parts put together as deployments, a push that replaces one of them, and a branch
that is merged back. Totals of parts on different clouds add up exactly.

``prices/whole_systems.jsonl`` holds the rows these stacks need from the price lists of 24 and
25 December 2026, so the totals below are what the shop and the site cost at real prices.
"""

from __future__ import annotations

import json
import shutil
from collections import Counter
from collections.abc import Mapping
from datetime import UTC, date, datetime
from decimal import Decimal
from functools import cache
from pathlib import Path
from typing import Final

import pytest
from support import fixture_snapshot as fixtures
from support.realism import REALISM

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.catalog import Catalog
from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.model import Estimate
from stackweight.history.merge import MergeSide, merge_systems
from stackweight.history.system import Part, SystemSettings, assemble
from stackweight.load.definitions import CompiledDefinitions, compile_definitions
from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.pricing.fetchers.base import PriceRow
from stackweight.pricing.snapshot_file import SnapshotHeader
from stackweight.pricing.snapshot_source import SnapshotPriceSource
from stackweight.scenario.evaluator import Evaluator
from stackweight.scenario.model import Scenario

STACKS: Final = fixtures.FIXTURES / "stacks"
AT: Final = datetime(2026, 12, 25, tzinfo=UTC)
CENT: Final = Decimal("0.01")

SHOP: Final = {
    "terraform": STACKS / "terraform" / "aws_realistic",
    "ansible": STACKS / "ansible" / "aws_realistic",
    "cloudformation": STACKS / "cloudformation" / "aws_realistic",
    "cdk": STACKS / "cdk" / "aws_realistic",
}
SITE: Final = {
    "terraform": STACKS / "terraform" / "azure_web",
    "arm": STACKS / "arm" / "azure_web",
    "bicep": STACKS / "bicep" / "azure_web",
}
PARTS: Final = {
    "shop": SHOP["terraform"],
    "site": SITE["bicep"],
    "store": STACKS / "kubernetes" / "shop",
    "pages": STACKS / "cloudformation" / "three_tier",
    "reports": STACKS / "terraform" / "aws_test_stack",
}
"""Five systems on two clouds in four formats, as folders of one repository."""


@cache
def _evaluator() -> Evaluator:
    path = REALISM / "prices" / "whole_systems.jsonl"
    rows = [
        PriceRow.model_validate({"effective_from": date(2026, 12, 25), **json.loads(line)})
        for line in path.read_text(encoding="utf-8").splitlines()[1:]
    ]
    headers = {
        provider: SnapshotHeader(
            provider=provider,
            source="realism",
            created_at=AT,
            row_count=len(rows),
            sha256_of_rows="0" * 64,
        )
        for provider in ("aws", "azure")
    }
    prices = SnapshotPriceSource(headers, rows)
    return Evaluator(Catalog.load_builtin(), prices, LibraryBenchmarks.load_builtin())


def _estimate(stack: ParsedStack, load: CompiledDefinitions | None = None) -> Estimate:
    # The totals are worked out by hand from the figures that are given.
    given = PricingAdjustments(worked_out_usage=False)
    baseline = Scenario(name="baseline", is_baseline=True, pricing=given)
    return _evaluator().evaluate(stack, baseline, load, with_sweep=False).estimate


@cache
def _load(name: str) -> CompiledDefinitions:
    path = fixtures.FIXTURES / "definitions" / f"{name}.yaml"
    return compile_definitions(path.read_text(encoding="utf-8"))


@cache
def _read(folder: Path) -> ParsedStack:
    return parse_stack(folder, ParseOptions())


def _charges(estimate: Estimate) -> Counter[tuple[str, str, str, str]]:
    """Every charge without the address, which differs between formats and folders."""
    return Counter(
        (line.component_id, line.unit, str(line.quantity), str(line.monthly_usd))
        for line in estimate.line_items
    )


def _one_folder(root: Path, parts: Mapping[str, Path]) -> ParsedStack:
    for name, source in parts.items():
        shutil.copytree(source, root / name)
    return parse_stack(root, ParseOptions())


def _parts(*names: str) -> list[Part]:
    return [Part(name, name, _read(PARTS[name])) for name in names]


def _system(*parts: Part) -> ParsedStack:
    return assemble(list(parts), SystemSettings(), lambda: AT)


@pytest.mark.parametrize(
    ("versions", "load", "at_rest", "with_load"),
    [
        (SHOP, "aws_realistic", "1254.58", "2637.27"),
        (SITE, "azure_web", "253.64", "259.37"),
    ],
    ids=["shop", "site"],
)
def test_every_format_costs_the_same(
    versions: Mapping[str, Path], load: str, at_rest: str, with_load: str
) -> None:
    for definitions, total in ((None, at_rest), (_load(load), with_load)):
        found = {name: _estimate(_read(path), definitions) for name, path in versions.items()}
        first = found["terraform"]
        assert first.totals.total_usd.quantize(CENT) == Decimal(total)
        for name, estimate in found.items():
            assert estimate.totals == first.totals, name
            assert _charges(estimate) == _charges(first), name


def test_manifests_cost_what_the_same_things_cost_in_terraform(tmp_path: Path) -> None:
    """The store's objects make three nodes, a load balancer and a disk; Terraform names them."""
    clouds = STACKS / "kubernetes" / "clouds"
    shutil.copytree(clouds / "base", tmp_path / "objects" / "k8s" / "base")
    shutil.copytree(clouds / "overlays" / "eks", tmp_path / "objects" / "k8s" / "overlays" / "eks")
    shutil.copytree(clouds / "terraform" / "eks", tmp_path / "objects" / "terraform")
    plain = tmp_path / "plain"
    plain.mkdir()
    plain.joinpath("main.tf").write_text(
        """
        provider "aws" { region = "ap-south-1" }
        resource "aws_eks_cluster" "store" {
          name    = "store"
          version = "1.35"
        }
        resource "aws_eks_node_group" "general" {
          cluster_name   = aws_eks_cluster.store.name
          instance_types = ["m7i.large"]
          scaling_config {
            min_size     = 3
            desired_size = 3
            max_size     = 20
          }
        }
        resource "aws_vpc" "main" { cidr_block = "10.0.0.0/16" }
        resource "aws_subnet" "a" {
          vpc_id            = aws_vpc.main.id
          cidr_block        = "10.0.0.0/20"
          availability_zone = "ap-south-1a"
        }
        resource "aws_subnet" "b" {
          vpc_id            = aws_vpc.main.id
          cidr_block        = "10.0.16.0/20"
          availability_zone = "ap-south-1b"
        }
        resource "aws_lb" "store" {
          load_balancer_type = "application"
          internal           = false
          subnets            = [aws_subnet.a.id, aws_subnet.b.id]
        }
        resource "aws_ebs_volume" "cache" {
          availability_zone = "ap-south-1a"
          type              = "gp3"
          size              = 32
        }
        """,
        encoding="utf-8",
    )
    objects = _estimate(parse_stack(tmp_path / "objects", ParseOptions()))
    terraform = _estimate(parse_stack(plain, ParseOptions()))
    # 73.00 cluster + 3 x 730 x 0.10605 + 3 x 20 GB x 0.0912 + 730 x 0.0239 + 2 x 730 x 0.005
    # + 32 GB x 0.0912
    assert objects.totals.total_usd == Decimal("338.3869")
    assert terraform.totals.total_usd == objects.totals.total_usd


def test_clouds_together_cost_the_sum_of_each(tmp_path: Path) -> None:
    alone = {name: _estimate(_read(path)).totals.total_usd for name, path in PARTS.items()}
    together = _estimate(_one_folder(tmp_path, PARTS))
    assert together.totals.total_usd == sum(alone.values())
    assert min(alone.values()) > 0


def test_every_way_to_the_same_system_costs_the_same(tmp_path: Path) -> None:
    load = _load("aws_realistic")
    scan = _estimate(_one_folder(tmp_path, PARTS), load)

    everything = _system(*_parts(*PARTS))
    before = _system(*_parts("shop", "site", "store"))
    main = _system(*_parts("shop", "site", "store", "reports"))
    branch = _system(*_parts("shop", "site", "store", "pages"))
    merged = merge_systems(MergeSide(before), MergeSide(main), MergeSide(branch), at=AT)
    assert merged.conflicts == []
    assert merged.stack is not None

    # A push of one deployment that takes the place of what was there under its name.
    old = _system(Part("shop", "shop", _read(PARTS["reports"])), *_parts("site"))
    new = _system(*_parts("shop", "site"))
    pushed = merge_systems(MergeSide(old), MergeSide(old), MergeSide(new), at=AT)
    assert pushed.stack is not None

    assert scan.totals.total_usd > 0
    for name, stack in (("deployments", everything), ("merged", merged.stack)):
        estimate = _estimate(stack, load)
        assert estimate.totals == scan.totals, name
        assert _charges(estimate) == _charges(scan), name
    assert _estimate(pushed.stack, load).totals == _estimate(new, load).totals
