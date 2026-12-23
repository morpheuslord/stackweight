"""The same infrastructure written in Terraform and in Ansible must estimate the same.

``fixtures/stacks/terraform/aws_test_stack`` and ``fixtures/stacks/ansible/aws_test_stack``
describe one stack resource for resource (VPC, subnets, gateways, security groups, load
balancer, target group, instances, database, cache, bucket and log group in ap-south-1).
Parsing both and building their graphs must give:

- the same resources (type and count), once Ansible addresses are mapped to Terraform ones;
- the same links between them (reference, catalog and derived edges);
- the same placement (region, zones, network and subnets);
- the same values for every attribute the catalog prices or sizes on;
- the same estimate with the same fixture prices: total, line items and unpriced items.

A difference is a gap in the Ansible path (module mapping, attribute normalisation or link
inference), so the fix belongs there, not in this test.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from decimal import Decimal
from functools import cache
from pathlib import Path
from typing import Any

import pytest
from support.fixture_snapshot import TEST_STACK_ANSIBLE, TEST_STACK_TERRAFORM, parity_snapshot

from stackweight.catalog.loader import Catalog
from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.engine import EstimateEngine
from stackweight.estimate.model import Estimate
from stackweight.graph.build import StackGraph, build_graph
from stackweight.models.values import AttrValue
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.pricing.snapshot_source import SnapshotPriceSource

CATALOG_DATA = Path(__file__).parents[2] / "src" / "stackweight" / "catalog" / "data"

# Ansible address (without the loop index) -> Terraform address (without the count index).
# Ansible addresses come from the playbook and task names; Terraform ones from the resource
# blocks. The index and any derived suffix (``#root_volume``) carry over unchanged.
ADDRESSES = {
    "ansible.site.vpc.aws_vpc": "aws_vpc.main",
    "ansible.site.public_subnet_a.aws_subnet": "aws_subnet.public_a",
    "ansible.site.public_subnet_b.aws_subnet": "aws_subnet.public_b",
    "ansible.site.private_subnet_a.aws_subnet": "aws_subnet.private_a",
    "ansible.site.private_subnet_b.aws_subnet": "aws_subnet.private_b",
    "ansible.site.internet_gateway.aws_internet_gateway": "aws_internet_gateway.igw",
    "ansible.site.nat_address.aws_eip": "aws_eip.nat",
    "ansible.site.nat_gateway.aws_nat_gateway": "aws_nat_gateway.nat",
    "ansible.site.alb_security_group.aws_security_group": "aws_security_group.alb",
    "ansible.site.api_security_group.aws_security_group": "aws_security_group.api",
    "ansible.site.api_instances.aws_instance": "aws_instance.api",
    "ansible.site.edge_load_balancer.aws_lb": "aws_lb.edge",
    "ansible.site.api_target_group.aws_lb_target_group": "aws_lb_target_group.api",
    "ansible.site.register_api_instances.aws_lb_target_group_attachment": (
        "aws_lb_target_group_attachment.api"
    ),
    "ansible.site.db_subnet_group.aws_db_subnet_group": "aws_db_subnet_group.db",
    "ansible.site.primary_database.aws_db_instance": "aws_db_instance.primary",
    "ansible.site.cache.aws_elasticache_cluster": "aws_elasticache_cluster.cache",
    "ansible.site.uploads_bucket.aws_s3_bucket": "aws_s3_bucket.uploads",
    "ansible.site.api_log_group.aws_cloudwatch_log_group": "aws_cloudwatch_log_group.api",
}
_ADDRESS = re.compile(r"^(?P<base>[^\[#]+)(?P<rest>(\[[^\]]*\])?(#.*)?)$")

# Usage figures for every usage-priced component, by Terraform address.
USAGE: dict[str, dict[str, Any]] = {
    "aws_cloudwatch_log_group.api": {"log_stored_bytes": 20 * 2**30},
    "aws_db_instance.primary": {"backup_stored_bytes": 50 * 2**30},
    "aws_elasticache_cluster.cache": {"backup_stored_bytes": 2 * 2**30},
    "aws_instance.api[0]": {"cpu_credit_vcpu_hours_per_month": 0},
    "aws_instance.api[1]": {"cpu_credit_vcpu_hours_per_month": 0},
    "aws_instance.api[2]": {"cpu_credit_vcpu_hours_per_month": 12},
    "aws_lb.edge": {
        "active_connections": 500,
        "bytes_processed_per_month": 100 * 2**30,
        "new_connections_per_s": 20,
        "rule_evaluations_per_s": 50,
    },
    "aws_s3_bucket.uploads": {
        "stored_bytes": 500 * 2**30,
        "get_requests_per_month": 2_000_000,
        "put_requests_per_month": 200_000,
    },
}


def to_terraform(address: str) -> str:
    """Map an Ansible address to the Terraform address of the same resource."""
    match = _ADDRESS.match(address)
    assert match, address
    base = ADDRESSES.get(match["base"])
    assert base is not None, f"no Terraform counterpart for {address}"
    return base + match["rest"]


@cache
def catalog() -> Catalog:
    return Catalog.load_builtin()


@cache
def priced_attributes() -> frozenset[str]:
    """Every attribute the shipped catalog reads (``attrs.<name>``), plus tags for selectors."""
    names = {"tags"}
    for path in CATALOG_DATA.rglob("*.yaml"):
        names.update(re.findall(r"attrs\.([a-z_0-9]+)", path.read_text(encoding="utf-8")))
    return frozenset(names)


@pytest.fixture(scope="module")
def graphs() -> tuple[StackGraph, StackGraph]:
    terraform = build_graph(parse_stack(TEST_STACK_TERRAFORM, ParseOptions()), catalog())
    ansible = build_graph(parse_stack(TEST_STACK_ANSIBLE, ParseOptions()), catalog())
    return terraform, ansible


def _translate(value: object, rename: Mapping[str, str]) -> object:
    if isinstance(value, str):
        return rename.get(value, value)
    if isinstance(value, list):
        return [_translate(v, rename) for v in value]
    return value


def _value(attr: AttrValue | None, rename: Mapping[str, str]) -> object:
    if attr is None:
        return "<absent>"
    if attr.is_unknown:
        return "<unknown>"
    return _translate(attr.value, rename)


def _ansible_names(ansible: StackGraph) -> dict[str, str]:
    return {address: to_terraform(address) for address in ansible.resources}


def test_same_resources(graphs: tuple[StackGraph, StackGraph]) -> None:
    terraform, ansible = graphs
    rename = _ansible_names(ansible)
    assert len(set(rename.values())) == len(rename), "two Ansible resources map to one"
    got = {rename[a]: r.type for a, r in ansible.resources.items()}
    want = {a: r.type for a, r in terraform.resources.items()}
    assert got == want


def test_same_links(graphs: tuple[StackGraph, StackGraph]) -> None:
    terraform, ansible = graphs
    rename = _ansible_names(ansible)

    def links(graph: StackGraph, name: Mapping[str, str]) -> set[tuple[str, str, str, str]]:
        return {
            (name.get(e.source, e.source), name.get(e.target, e.target), e.kind, e.attribute or "")
            for e in graph.edges
        }

    assert links(ansible, rename) == links(terraform, {})


def test_same_placement(graphs: tuple[StackGraph, StackGraph]) -> None:
    terraform, ansible = graphs
    rename = _ansible_names(ansible)
    for address, resource in ansible.resources.items():
        theirs = terraform.resources[rename[address]].placement
        for key in ("region", "zone", "network_id", "subnet_id"):
            got = _value(getattr(resource.placement, key), rename)
            want = _value(getattr(theirs, key), {})
            assert got == want, f"{address} placement.{key}: {got!r} != {want!r}"


def test_same_priced_attributes(graphs: tuple[StackGraph, StackGraph]) -> None:
    terraform, ansible = graphs
    rename = _ansible_names(ansible)
    names = priced_attributes()
    for address, resource in ansible.resources.items():
        theirs = terraform.resources[rename[address]]
        keys = (set(resource.attributes) | set(theirs.attributes)) & names
        for key in sorted(keys):
            got = _value(resource.attributes.get(key), rename)
            want = _value(theirs.attributes.get(key), {})
            assert got == want, f"{address}.{key}: {got!r} != {want!r}"


def _estimate(graph: StackGraph, prices: Path, usage: Mapping[str, Mapping[str, Any]]) -> Estimate:
    figures = {a: {k: Decimal(v) for k, v in u.items()} for a, u in usage.items()}
    engine = EstimateEngine(catalog(), SnapshotPriceSource.load([prices]))
    return engine.estimate(graph, figures, PricingAdjustments())


def _lines(estimate: Estimate, name: Mapping[str, str]) -> list[tuple[str, ...]]:
    return sorted(
        (
            name.get(li.address, li.address),
            li.component_id,
            li.category,
            str(li.quantity),
            str(li.monthly_usd),
            ",".join(li.price_skus),
            _renamed(li.reason or "", name),
        )
        for li in estimate.line_items
    )


@pytest.mark.parametrize("with_usage", [False, True], ids=["baseline", "usage"])
def test_same_estimate(
    graphs: tuple[StackGraph, StackGraph], tmp_path: Path, with_usage: bool
) -> None:
    terraform, ansible = graphs
    rename = _ansible_names(ansible)
    back = {v: k for k, v in rename.items()}
    prices = parity_snapshot(tmp_path)
    usage = USAGE if with_usage else {}
    tf = _estimate(terraform, prices, usage)
    an = _estimate(ansible, prices, {back[a]: u for a, u in usage.items()})

    assert _lines(an, rename) == _lines(tf, {})
    assert an.totals == tf.totals
    assert an.range_usd == tf.range_usd
    assert {rename[a]: s for a, s in an.resource_states.items()} == dict(tf.resource_states)
    assert _reasons(an, rename) == _reasons(tf, {})
    assert an.coverage == tf.coverage


def test_fixture_totals(graphs: tuple[StackGraph, StackGraph], tmp_path: Path) -> None:
    """The figure both versions must reach with the fixture prices and no usage."""
    terraform, _ = graphs
    estimate = _estimate(terraform, parity_snapshot(tmp_path), {})
    assert estimate.totals.total_usd == Decimal("370.63")


def _renamed(text: str, name: Mapping[str, str]) -> str:
    """Spell every Ansible address in ``text`` (a reason) as its Terraform address."""
    for address in sorted(name, key=len, reverse=True):
        text = text.replace(address, name[address])
    return text


def _reasons(estimate: Estimate, name: Mapping[str, str]) -> dict[str, str]:
    out = {}
    for address, reason in estimate.resource_reasons.items():
        mapped = name.get(address, address)
        out[mapped] = _renamed(reason, name)
    return out
