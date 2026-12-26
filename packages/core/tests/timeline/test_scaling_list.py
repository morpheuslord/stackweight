"""The list of what scales: every named part gives its gap, every followed one has its test."""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from functools import cache
from pathlib import Path
from typing import Any

import pytest
from support.estimating import resource
from support.modelled import model_from
from support.scenarios import make_stack

from stackweight.catalog import Catalog
from stackweight.graph.build import build_graph
from stackweight.models.graph import Edge, EdgeKind
from stackweight.models.resource import Resource
from stackweight.timeline.infra import Group
from stackweight.timeline.links import Links
from stackweight.timeline.listed import ITSELF, Listed, listed, note_listed, scaling_list
from stackweight.timeline.model import Pool

TESTS = Path(__file__).parent.parent
PROVIDERS = ("aws", "azure", "gcp", "kubernetes")
EVERY = [entry for provider in PROVIDERS for entry in scaling_list(provider)]
NAMED = [e for e in EVERY if e.state == "named"]
FOLLOWED = [e for e in EVERY if e.state == "followed"]


def put(attrs: dict[str, Any], path: str, value: object) -> None:
    """Set a value at a path of nested blocks."""
    *blocks, last = path.split(".")
    for block in blocks:
        attrs = attrs.setdefault(block, {})
    attrs[last] = value


def links_with(entry: Listed) -> Links:
    """Return a stack that has one resource of the entry's type, which scales."""
    provider = next(p for p in PROVIDERS if entry in scaling_list(p))
    own: dict[str, Any] = {}
    if entry.when:
        path, _, wanted = entry.when[0].partition("=")
        put(own, path, wanted or "x")
    asker = next((kind for kind in entry.by if kind != ITSELF), None)
    address = f"{entry.type}.it"
    items: list[Resource] = []
    edges = []
    if asker is not None:
        given = {"scalable_dimension": entry.dimension} if entry.dimension else {}
        items.append(resource(f"{asker}.scaler", attrs=given, provider=provider))
        edges.append(Edge(source=f"{asker}.scaler", target=address, kind=EdgeKind.REFERENCE))
    items.append(resource(address, attrs=own, provider=provider))
    return Links(build_graph(make_stack(items, edges=edges), Catalog.load_builtin()))


@pytest.mark.parametrize("entry", NAMED, ids=lambda e: e.key)
def test_a_named_part_gives_its_gap_under_load(entry: Listed) -> None:
    address = f"{entry.type}.it"
    links = links_with(entry)
    pool = Pool(address, (address,), Group(address, entry.type, "any"), 1.0)
    gaps = [g for g in note_listed(links, [pool], {address: 0}) if entry.why in g[2]]
    assert [(label, kind) for label, kind, _ in gaps] == [(address, "scaling")]
    assert gaps[0][2].startswith(f"the scaling of {entry.what}")


@pytest.mark.parametrize("entry", NAMED, ids=lambda e: e.key)
def test_without_load_only_what_the_code_asks_for_is_named(entry: Listed) -> None:
    gaps = [g for g in note_listed(links_with(entry), [], {}) if entry.why in g[2]]
    assert len(gaps) == int(entry.is_asked_for and not entry.loaded)


def _followed(tree: ast.AST) -> Iterator[str]:
    for node in ast.walk(tree):
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Attribute)
            and node.func.attr == "follows"
        ):
            yield from (a.value for a in node.args if isinstance(a, ast.Constant))


@cache
def proven() -> frozenset[str]:
    """Return what the ``follows`` marks of all tests name."""
    texts = (f.read_text("utf-8") for f in sorted(TESTS.rglob("test_*.py")))
    return frozenset(k for t in texts if "mark.follows(" in t for k in _followed(ast.parse(t)))


@pytest.mark.parametrize("entry", FOLLOWED, ids=lambda e: e.key)
def test_a_followed_part_has_a_test_that_says_so(entry: Listed) -> None:
    """Mark it with ``@pytest.mark.follows("aws_msk_cluster: broker storage")``."""
    assert entry.key in proven()


def test_no_test_follows_what_the_list_does_not_have() -> None:
    assert proven() <= {e.key for e in FOLLOWED}


@pytest.mark.parametrize("provider", PROVIDERS)
def test_entries_are_whole_and_unique(provider: str) -> None:
    entries = scaling_list(provider)
    assert len({e.key for e in entries}) == len(entries)
    for entry in entries:
        assert re.match(r"https://", entry.source), entry.key
        assert entry.what, entry.key
        assert entry.why, entry.key
        assert not entry.why.endswith("."), entry.key
        assert entry.by, entry.key


PREFIXES = {"aws": "aws_", "azure": "azurerm_", "gcp": "google_", "kubernetes": "kubernetes_"}


@pytest.mark.parametrize("provider", PROVIDERS)
def test_a_list_has_all_of_its_own_provider_and_nothing_else(provider: str) -> None:
    """A type in two lists would be named twice, and one in another's list isn't found."""
    assert {
        e.type for e in scaling_list(provider) if not e.type.startswith(PREFIXES[provider])
    } == (set())


def test_the_node_pools_of_every_cloud_are_in_its_list() -> None:
    pools = {
        "aws": "aws_eks_node_group",
        "azure": "azurerm_kubernetes_cluster_node_pool",
        "gcp": "google_container_node_pool",
    }
    for provider, kind in pools.items():
        assert [e.state for e in listed(provider, kind)] == ["followed"]


def test_a_cluster_with_two_named_parts_says_each_once() -> None:
    attrs = {"enable_autopilot": True, "cluster_autoscaling": [{"enabled": True}]}
    items = [resource("google_container_cluster.main", attrs=attrs, provider="gcp")]
    links = Links(build_graph(make_stack(items), Catalog.load_builtin()))
    whats = [why.split(" is not followed")[0] for _, _, why in note_listed(links, [], {})]
    assert sorted(whats) == [
        "the scaling of node pools that GKE makes itself",
        "the scaling of the nodes under Autopilot's pods",
    ]


def test_a_gap_reaches_the_result_with_the_range_of_the_code() -> None:
    text = """
version: 1
drivers: {rate: {kind: count, value: 10}}
actions:
  read:
    rate: drivers.rate
    request: {at: aws_instance.web, steps: [{do: compute, time: 5ms}]}
"""
    target = {
        "scalable_dimension": "elasticache:replication-group:Replicas",
        "resource_id": "replication-group/main",
        "min_capacity": 2,
        "max_capacity": 5,
    }
    items = [
        resource("aws_instance.web", attrs={"instance_type": "m6i.large"}),
        resource("aws_elasticache_replication_group.main", attrs={"replication_group_id": "main"}),
        resource("aws_appautoscaling_target.it", attrs=target),
    ]
    model, _ = model_from(text, items)
    said = [g for g in model.gaps if g[0] == "aws_elasticache_replication_group.main"]
    assert len(said) == 1
    assert "aws_appautoscaling_target.it" in said[0][2]
    assert said[0][2].endswith("The code allows between 2 and 5 replicas for each shard.")
