"""The same Azure infrastructure in Terraform, Bicep and ARM JSON must estimate the same.

Each stack below is written in Terraform and in Bicep, and three of them in ARM JSON too.
Every version must give the same resources, the same links, the same placement, the same
values for every attribute the catalog reads, the same access map and the same estimate with
the same fixture prices, line by line. One load definition gives them the same load.

Azure names a resource by its symbol in Bicep and by its name in ARM JSON, so versions are
matched by type and name. The links that Terraform writes as resources of their own (a subnet
with its route table) have no name; they are matched by what they link.

A difference is a gap in the Azure path, so the fix belongs there, not in this test.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from functools import cache
from pathlib import Path
from typing import Any

import pytest
from support.fixture_snapshot import FIXTURES, azure_snapshot

from stackweight.access import access_map
from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.catalog.loader import Catalog
from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.engine import EstimateEngine
from stackweight.estimate.model import Estimate
from stackweight.graph.build import StackGraph, build_graph
from stackweight.load.definitions import compile_definitions
from stackweight.models.graph import EdgeKind
from stackweight.models.resource import Resource
from stackweight.models.values import AttrValue
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.pricing.snapshot_source import SnapshotPriceSource
from stackweight.scenario.evaluator import Evaluator
from stackweight.scenario.model import Scenario

STACKS = FIXTURES / "stacks"
CATALOG_DATA = Path(__file__).parents[3] / "src" / "stackweight" / "catalog" / "data"

BASELINES = {
    "azure_aks_platform": Decimal("2252.16"),
    "azure_events": Decimal("53.68"),
    "azure_hub_spoke": Decimal("2056.01"),
    "azure_scale_set": Decimal("1213.42"),  # with 3 data disks of 256 GB at 36.75
    "azure_web": Decimal("268.97"),
    "azure_web_sql": Decimal("2670.55"),
}
"""What every version of a stack costs a month with the fixture prices and no figures given."""

VERSIONS = sorted(
    f"{kind}/{name}"
    for name in BASELINES
    for kind in ("arm", "bicep")
    if (STACKS / kind / name).is_dir()
)

USAGE = {
    "azurerm_lb:lb-web-prod": {"bytes_processed_per_month": 400 * 2**30},
    "azurerm_private_dns_zone:web-prod.postgres.database.azure.com": {"queries_per_month": 5e6},
    "azurerm_storage_account:webassetsprod": {
        "read_operations_per_month": 4e6,
        "stored_bytes": 800 * 2**30,
        "write_operations_per_month": 3e5,
    },
}
"""Usage of every usage-priced component of ``azure_web``."""

LINK_TYPES = re.compile(r"_association$|_attachment$|^azurerm_role_assignment$")
IMPLIED = {"azurerm_resource_group"}
"""A template deployed into a group does not declare the group."""

ONLY_WRITTEN_IN_ARM = {
    ("azurerm_private_dns_zone", "location"),
    ("azurerm_monitor_autoscale_setting", "enabled"),
}
"""Attributes that a template has to write and Terraform has no argument for or leaves out."""

NOT_READ_FROM_TERRAFORM = {"azurerm_kubernetes_cluster", "azurerm_kubernetes_cluster_node_pool"}
"""Types whose subnet only the templates give the graph."""


@cache
def catalog() -> Catalog:
    return Catalog.load_builtin()


@cache
def catalog_attributes() -> frozenset[str]:
    names = {"tags"}
    for path in (CATALOG_DATA / "azure").rglob("*.yaml"):
        names.update(re.findall(r"attrs\.([a-z_0-9]+)", path.read_text(encoding="utf-8")))
    return frozenset(names)


@dataclass(frozen=True)
class Version:
    """One version of a stack with a name for every resource that all versions share."""

    graph: StackGraph
    names: Mapping[str, str]
    warnings: tuple[str, ...]

    @classmethod
    def load(cls, directory: Path) -> Version:
        parsed = parse_stack(directory, ParseOptions())
        graph = build_graph(parsed, catalog())
        names: dict[str, str] = {}
        for address, resource in graph.resources.items():
            names[address] = cls._name(graph, resource)
        twice = {n for n, count in Counter(names.values()).items() if count > 1}
        assert not twice, f"{directory}: these names are not unique: {sorted(twice)}"
        return cls(graph, names, tuple(w.code for w in parsed.warnings))

    @classmethod
    def _name(cls, graph: StackGraph, resource: Resource) -> str:
        if resource.derived_from:
            return cls._own(graph, resource.derived_from) + "#" + resource.address.partition("#")[2]
        if not LINK_TYPES.search(resource.type):
            return cls._own(graph, resource.address)
        ends = {
            cls._own(graph, e.target)
            for e in graph.edges
            if e.source == resource.address and e.kind == EdgeKind.REFERENCE
        }
        return f"{resource.type}({', '.join(sorted(e for e in ends if 'resource_group' not in e))})"

    @staticmethod
    def _own(graph: StackGraph, address: str) -> str:
        resource = graph.resources[address]
        name = resource.attributes["name"].value
        network = resource.placement.network_id.value
        if resource.type.startswith(("azurerm_subnet", "azurerm_virtual_network_p")):
            assert isinstance(network, str), address
            name = f"{graph.resources[network].attributes['name'].value}/{name}"
        return f"{resource.type}:{name}"

    def renamed(self, text: str) -> str:
        """Spell every address in ``text`` as the shared name."""
        for address in sorted(self.names, key=len, reverse=True):
            text = re.sub(
                rf"{re.escape(address)}(\.id\b)?", lambda _, a=address: self.names[a], text
            )
        return text

    def value(self, attr: AttrValue | None) -> object:
        """Return a value for comparing: unknowns alike, objects without empty members."""
        if attr is None:
            return "<absent>"
        return "<unknown>" if attr.is_unknown else self._plain(attr.value)

    def _plain(self, value: object) -> object:
        if isinstance(value, str):
            return self.names.get(value, value)
        if isinstance(value, list):
            return [self._plain(v) for v in value]
        if isinstance(value, dict):
            return {k: self._plain(v) for k, v in value.items()}
        return value

    @property
    def resources(self) -> dict[str, Resource]:
        """The resources by shared name, without those that are implied."""
        return {self.names[a]: r for a, r in self.graph.resources.items() if r.type not in IMPLIED}


@cache
def version(name: str) -> Version:
    return Version.load(STACKS / name)


@pytest.fixture(params=VERSIONS)
def pair(request: pytest.FixtureRequest) -> tuple[Version, Version]:
    """The Terraform version of a stack and another one."""
    return version(f"terraform/{Path(request.param).name}"), version(request.param)


def test_same_resources(pair: tuple[Version, Version]) -> None:
    terraform, other = pair
    assert {k: r.type for k, r in other.resources.items()} == {
        k: r.type for k, r in terraform.resources.items()
    }


def test_no_warnings(pair: tuple[Version, Version]) -> None:
    assert pair[1].warnings == ()


def test_same_links(pair: tuple[Version, Version]) -> None:
    terraform, other = pair

    def links(v: Version) -> set[tuple[str, str, str]]:
        return {
            (v.names[e.source], v.names[e.target], e.kind)
            for e in v.graph.edges
            if v.graph.resources[e.target].type not in IMPLIED
        }

    only_named = {
        # The route's origins are a dependsOn in a template, which says nothing about traffic.
        ("azurerm_cdn_frontdoor_route:all", "azurerm_cdn_frontdoor_origin:app", "reference"),
        # Terraform names the namespace next to the hub, a template only the hub.
        (
            "azurerm_eventhub_consumer_group:functions",
            "azurerm_eventhub_namespace:evhns-orders-prod",
            "reference",
        ),
    }
    assert links(other) - links(terraform) == set()
    assert links(terraform) - links(other) <= only_named


def test_same_placement(pair: tuple[Version, Version]) -> None:
    terraform, other = pair
    for name, resource in other.resources.items():
        theirs = terraform.resources[name]
        for key in ("region", "zone", "network_id", "subnet_id"):
            want = terraform.value(getattr(theirs.placement, key))
            if want == "<unknown>" and resource.type in NOT_READ_FROM_TERRAFORM:
                continue
            assert other.value(getattr(resource.placement, key)) == want, f"{name} {key}"


def test_same_attributes(pair: tuple[Version, Version]) -> None:
    terraform, other = pair
    for name, resource in other.resources.items():
        theirs = terraform.resources[name]
        keys = (set(resource.attributes) | set(theirs.attributes)) & catalog_attributes()
        for key in sorted(keys):
            if (resource.type, key) in ONLY_WRITTEN_IN_ARM:
                continue
            got, want = resource.attributes.get(key), theirs.attributes.get(key)
            assert other.value(got) == terraform.value(want), f"{name}.{key}"


def test_same_access(pair: tuple[Version, Version]) -> None:
    def reached(v: Version) -> dict[str, tuple[Any, ...]]:
        found, _ = access_map(v.graph)
        return {
            v.names[r.address]: (
                r.level,
                r.public_address,
                sorted((o.kind, v.renamed(o.name or ""), o.ports) for o in r.origins),
            )
            for r in found.reach
        }

    terraform, other = pair
    assert reached(other) == reached(terraform)


def _estimate(v: Version, prices: Path, usage: Mapping[str, Mapping[str, float]]) -> Estimate:
    figures = {a: usage[name] for a, name in v.names.items() if name in usage}
    engine = EstimateEngine(catalog(), SnapshotPriceSource.load([prices]))
    return engine.estimate(v.graph, figures, PricingAdjustments())


def _lines(v: Version, estimate: Estimate) -> list[tuple[str, ...]]:
    return sorted(
        (
            v.names[li.address],
            li.component_id,
            li.category,
            str(li.quantity),
            str(li.monthly_usd),
            ",".join(li.price_skus),
            v.renamed(li.reason or ""),
        )
        for li in estimate.line_items
    )


@pytest.mark.parametrize("usage", [{}, USAGE], ids=["baseline", "usage"])
def test_same_estimate(
    pair: tuple[Version, Version], tmp_path: Path, usage: Mapping[str, Mapping[str, float]]
) -> None:
    terraform, other = pair
    prices = azure_snapshot(tmp_path)
    theirs, ours = _estimate(terraform, prices, usage), _estimate(other, prices, usage)
    assert _lines(other, ours) == _lines(terraform, theirs)
    assert ours.totals == theirs.totals
    assert ours.range_usd == theirs.range_usd
    states = {
        terraform.names[a]: s
        for a, s in theirs.resource_states.items()
        if terraform.graph.resources[a].type not in IMPLIED
    }
    assert {
        other.names[a]: s
        for a, s in ours.resource_states.items()
        if other.graph.resources[a].type not in IMPLIED
    } == states


@pytest.mark.parametrize("name", sorted(BASELINES))
def test_baseline_totals(name: str, tmp_path: Path) -> None:
    """The figure every version must reach. The fixture has no prices for some usage."""
    estimate = _estimate(version(f"terraform/{name}"), azure_snapshot(tmp_path), {})
    assert estimate.totals.total_usd.quantize(Decimal("0.01")) == BASELINES[name]
    missing = [li for li in estimate.line_items if not li.priced]
    assert all(li.category != "fixed" or "known after apply" in (li.reason or "") for li in missing)


def test_usage_prices_every_component(tmp_path: Path) -> None:
    estimate = _estimate(version("bicep/azure_web"), azure_snapshot(tmp_path), USAGE)
    assert [li for li in estimate.line_items if not li.priced] == []


@pytest.mark.parametrize("kind", ["arm", "bicep"])
def test_same_evaluation(kind: str, tmp_path: Path) -> None:
    """One load definition gives the same load, usage and cost on every version."""
    prices = SnapshotPriceSource.load([azure_snapshot(tmp_path)])
    evaluator = Evaluator(catalog(), prices, LibraryBenchmarks.load_builtin())
    text = (FIXTURES / "definitions" / "azure_web.yaml").read_text(encoding="utf-8")
    definitions = compile_definitions(text)
    baseline = Scenario(name="baseline", is_baseline=True)

    def run(name: str) -> tuple[Any, ...]:
        shared = version(name)
        stack = parse_stack(STACKS / name, ParseOptions())
        found = evaluator.evaluate(stack, baseline, definitions, with_sweep=False)
        assert found.load is not None
        assert found.load.diagnostics == []
        assert found.load.routing.unserved == []
        load = {
            (shared.names[u.address], u.dimension): (u.demand.per_s_avg, u.util_peak, u.band)
            for u in found.load.utilisation
        }
        hops = {
            (shared.renamed(h.source), shared.renamed(h.target), h.operation, h.per_s_avg)
            for h in found.load.routing.hops
        }
        usage = {shared.names[a]: keys for a, keys in found.load.usage.items()}
        return load, hops, usage, _lines(shared, found.estimate), found.estimate.totals

    terraform = run("terraform/azure_web")
    assert len(terraform[1]) >= 8
    assert run(f"{kind}/azure_web") == terraform
