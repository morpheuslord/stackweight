"""The same infrastructure written in Terraform and in Ansible must estimate the same.

Two pairs of fixtures describe one stack each, resource for resource:

- ``aws_test_stack``: VPC, subnets, gateways, security groups, load balancer, target group,
  instances, database, cache, bucket and log group in ap-south-1;
- ``aws_realistic``: a shop's traffic route in ap-south-1: CloudFront in front of an
  application load balancer and the uploads bucket, API servers and queue workers in two
  zones, Redis, a Multi-AZ PostgreSQL primary with a read replica, an SQS queue with a
  dead-letter queue, NAT egress, route tables and CloudWatch log groups.

Parsing both versions of a pair and building their graphs must give:

- the same resources (type and count), once Ansible addresses are mapped to Terraform ones;
- the same links between them (reference, catalog and derived edges);
- the same placement (region, zones, network and subnets);
- the same values for every attribute the catalog prices or sizes on;
- the same estimate with the same fixture prices: total, line items and unpriced items.

The realistic pair also has a load definition (``fixtures/definitions/aws_realistic.yaml``)
whose targets are selectors, so the one file fits both versions: evaluating it must give the
same utilisation, bottlenecks, load flow and priced usage.

A difference is a gap in the Ansible path (module mapping, attribute normalisation or link
inference), so the fix belongs there, not in this test.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from functools import cache
from pathlib import Path
from typing import Any

import pytest
from support.fixture_snapshot import (
    REALISTIC_ANSIBLE,
    REALISTIC_DEFINITIONS,
    REALISTIC_TERRAFORM,
    TEST_STACK_ANSIBLE,
    TEST_STACK_TERRAFORM,
    parity_snapshot,
    realistic_snapshot,
)

from stackweight.benchmarks.source import LibraryBenchmarks
from stackweight.catalog.loader import Catalog
from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.engine import EstimateEngine
from stackweight.estimate.model import Estimate
from stackweight.graph.build import StackGraph, build_graph
from stackweight.load.definitions import compile_definitions
from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.values import AttrValue
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.pricing.snapshot_source import SnapshotPriceSource
from stackweight.scenario.evaluator import Evaluation, Evaluator
from stackweight.scenario.model import Scenario

CATALOG_DATA = Path(__file__).parents[2] / "src" / "stackweight" / "catalog" / "data"
_ADDRESS = re.compile(r"^(?P<base>[^\[#]+)(?P<rest>(\[[^\]]*\])?(#.*)?)$")


@dataclass(frozen=True)
class Pair:
    """One stack written twice, and how to compare the two versions.

    Attributes:
        terraform: The Terraform fixture directory.
        ansible: The Ansible fixture directory.
        snapshot: Writes the pair's fixture price snapshot into a directory.
        addresses: Ansible address (without the loop index) to Terraform address (without the
            count index). The index and any derived suffix (``#root_volume``) carry over.
        exact: Whole Ansible addresses whose Terraform address is not the base plus the
            index (a listener the playbook makes from a list, which Terraform declares once).
        usage: Usage figures for every usage-priced component, by Terraform address.
        baseline_total: The total both versions reach with the fixture prices and no usage.
    """

    terraform: Path
    ansible: Path
    snapshot: Callable[[Path], Path]
    addresses: Mapping[str, str]
    exact: Mapping[str, str] = field(default_factory=dict)
    usage: Mapping[str, Mapping[str, Any]] = field(default_factory=dict)
    baseline_total: Decimal = Decimal(0)

    def to_terraform(self, address: str) -> str:
        """Map an Ansible address to the Terraform address of the same resource."""
        match = _ADDRESS.match(address)
        assert match, address
        exact = self.exact.get(match["base"] + (match.group(3) or ""))
        if exact is not None:
            return exact + (match.group(4) or "")
        base = self.addresses.get(match["base"])
        assert base is not None, f"no Terraform counterpart for {address}"
        return base + match["rest"]


TEST_STACK = Pair(
    terraform=TEST_STACK_TERRAFORM,
    ansible=TEST_STACK_ANSIBLE,
    snapshot=parity_snapshot,
    addresses={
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
    },
    usage={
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
    },
    baseline_total=Decimal("371.49"),
)

REALISTIC = Pair(
    terraform=REALISTIC_TERRAFORM,
    ansible=REALISTIC_ANSIBLE,
    snapshot=realistic_snapshot,
    addresses={
        "ansible.site.vpc.aws_vpc": "aws_vpc.main",
        "ansible.site.public_subnet_a.aws_subnet": "aws_subnet.public_a",
        "ansible.site.public_subnet_b.aws_subnet": "aws_subnet.public_b",
        "ansible.site.private_subnet_a.aws_subnet": "aws_subnet.private_a",
        "ansible.site.private_subnet_b.aws_subnet": "aws_subnet.private_b",
        "ansible.site.internet_gateway.aws_internet_gateway": "aws_internet_gateway.igw",
        "ansible.site.nat_address.aws_eip": "aws_eip.nat",
        "ansible.site.nat_gateway.aws_nat_gateway": "aws_nat_gateway.nat",
        "ansible.site.public_route_table.aws_route_table": "aws_route_table.public",
        "ansible.site.public_route_table.aws_route_table_association": (
            "aws_route_table_association.public"
        ),
        "ansible.site.private_route_table.aws_route_table": "aws_route_table.private",
        "ansible.site.private_route_table.aws_route_table_association": (
            "aws_route_table_association.private"
        ),
        "ansible.site.alb_security_group.aws_security_group": "aws_security_group.alb",
        "ansible.site.api_security_group.aws_security_group": "aws_security_group.api",
        "ansible.site.worker_security_group.aws_security_group": "aws_security_group.worker",
        "ansible.site.cache_security_group.aws_security_group": "aws_security_group.cache",
        "ansible.site.database_security_group.aws_security_group": "aws_security_group.db",
        "ansible.site.db_subnet_group.aws_db_subnet_group": "aws_db_subnet_group.db",
        "ansible.site.primary_database.aws_db_instance": "aws_db_instance.primary",
        "ansible.site.read_replica.aws_db_instance": "aws_db_instance.replica",
        "ansible.site.cache_subnet_group.aws_elasticache_subnet_group": (
            "aws_elasticache_subnet_group.cache"
        ),
        "ansible.site.cache.aws_elasticache_cluster": "aws_elasticache_cluster.cache",
        "ansible.site.uploads_bucket.aws_s3_bucket": "aws_s3_bucket.uploads",
        "ansible.site.jobs_dead_letter_queue.aws_sqs_queue": "aws_sqs_queue.jobs_dlq",
        "ansible.site.jobs_queue.aws_sqs_queue": "aws_sqs_queue.jobs",
        "ansible.site.api_instances.aws_instance": "aws_instance.api",
        "ansible.site.worker_instances.aws_instance": "aws_instance.worker",
        "ansible.site.api_log_group.aws_cloudwatch_log_group": "aws_cloudwatch_log_group.api",
        "ansible.site.worker_log_group.aws_cloudwatch_log_group": (
            "aws_cloudwatch_log_group.worker"
        ),
        "ansible.site.api_target_group.aws_lb_target_group": "aws_lb_target_group.api",
        "ansible.site.register_api_instances.aws_lb_target_group_attachment": (
            "aws_lb_target_group_attachment.api"
        ),
        "ansible.site.edge_load_balancer.aws_lb": "aws_lb.edge",
        "ansible.site.cdn_distribution.aws_cloudfront_distribution": (
            "aws_cloudfront_distribution.web"
        ),
    },
    exact={"ansible.site.edge_load_balancer.aws_lb_listener[0]": "aws_lb_listener.https"},
    usage={
        "aws_cloudfront_distribution.web": {
            "bytes_out_per_month": 9 * 2**40,
            "requests_per_month": 220_000_000,
        },
        "aws_cloudwatch_log_group.api": {
            "log_bytes_ingested_per_month": 60 * 2**30,
            "log_stored_bytes": 15 * 2**30,
        },
        "aws_cloudwatch_log_group.worker": {
            "log_bytes_ingested_per_month": 2**30,
            "log_stored_bytes": 2**30,
        },
        "aws_db_instance.primary": {"backup_stored_bytes": 60 * 2**30},
        "aws_lb.edge": {
            "active_connections": 600,
            "bytes_processed_per_month": 2 * 2**40,
            "new_connections_per_s": 12,
            "rule_evaluations_per_s": 0,
        },
        "aws_s3_bucket.uploads": {
            "stored_bytes": 900 * 2**30,
            "get_requests_per_month": 2_000_000,
            "put_requests_per_month": 900_000,
        },
        "aws_sqs_queue.jobs": {"requests_per_month": 2_000_000},
        "aws_sqs_queue.jobs_dlq": {"requests_per_month": 50_000},
    },
    baseline_total=Decimal("1255.93"),
)

PAIRS = {"aws_test_stack": TEST_STACK, "aws_realistic": REALISTIC}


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


@cache
def parsed(directory: Path) -> ParsedStack:
    return parse_stack(directory, ParseOptions())


@cache
def graph_of(directory: Path) -> StackGraph:
    return build_graph(parsed(directory), catalog())


@pytest.fixture(params=sorted(PAIRS), scope="module")
def pair(request: pytest.FixtureRequest) -> Pair:
    return PAIRS[request.param]


@pytest.fixture(scope="module")
def graphs(pair: Pair) -> tuple[StackGraph, StackGraph]:
    return graph_of(pair.terraform), graph_of(pair.ansible)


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


def _ansible_names(pair: Pair, ansible: StackGraph) -> dict[str, str]:
    return {address: pair.to_terraform(address) for address in ansible.resources}


def test_same_resources(pair: Pair, graphs: tuple[StackGraph, StackGraph]) -> None:
    terraform, ansible = graphs
    rename = _ansible_names(pair, ansible)
    assert len(set(rename.values())) == len(rename), "two Ansible resources map to one"
    got = {rename[a]: r.type for a, r in ansible.resources.items()}
    want = {a: r.type for a, r in terraform.resources.items()}
    assert got == want


def test_same_links(pair: Pair, graphs: tuple[StackGraph, StackGraph]) -> None:
    terraform, ansible = graphs
    rename = _ansible_names(pair, ansible)

    def links(graph: StackGraph, name: Mapping[str, str]) -> set[tuple[str, str, str, str]]:
        return {
            (name.get(e.source, e.source), name.get(e.target, e.target), e.kind, e.attribute or "")
            for e in graph.edges
        }

    assert links(ansible, rename) == links(terraform, {})


def test_same_placement(pair: Pair, graphs: tuple[StackGraph, StackGraph]) -> None:
    terraform, ansible = graphs
    rename = _ansible_names(pair, ansible)
    for address, resource in ansible.resources.items():
        theirs = terraform.resources[rename[address]].placement
        for key in ("region", "zone", "network_id", "subnet_id"):
            got = _value(getattr(resource.placement, key), rename)
            want = _value(getattr(theirs, key), {})
            assert got == want, f"{address} placement.{key}: {got!r} != {want!r}"


def test_same_priced_attributes(pair: Pair, graphs: tuple[StackGraph, StackGraph]) -> None:
    terraform, ansible = graphs
    rename = _ansible_names(pair, ansible)
    names = priced_attributes()
    for address, resource in ansible.resources.items():
        theirs = terraform.resources[rename[address]]
        keys = (set(resource.attributes) | set(theirs.attributes)) & names
        for key in sorted(keys):
            got = _value(resource.attributes.get(key), rename)
            want = _value(theirs.attributes.get(key), {})
            assert got == want, f"{address}.{key}: {got!r} != {want!r}"


def _estimate(graph: StackGraph, prices: Path, usage: Mapping[str, Mapping[str, Any]]) -> Estimate:
    figures = {a: {k: float(v) for k, v in u.items()} for a, u in usage.items()}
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
    pair: Pair, graphs: tuple[StackGraph, StackGraph], tmp_path: Path, with_usage: bool
) -> None:
    terraform, ansible = graphs
    rename = _ansible_names(pair, ansible)
    back = {v: k for k, v in rename.items()}
    prices = pair.snapshot(tmp_path)
    usage = pair.usage if with_usage else {}
    tf = _estimate(terraform, prices, usage)
    an = _estimate(ansible, prices, {back[a]: u for a, u in usage.items()})

    assert _lines(an, rename) == _lines(tf, {})
    assert an.totals == tf.totals
    assert an.range_usd == tf.range_usd
    assert {rename[a]: s for a, s in an.resource_states.items()} == dict(tf.resource_states)
    assert _reasons(an, rename) == _reasons(tf, {})
    assert an.coverage == tf.coverage
    assert not [li for li in tf.line_items if (li.reason or "").startswith("expression_failed")]


def test_fixture_totals(pair: Pair, graphs: tuple[StackGraph, StackGraph], tmp_path: Path) -> None:
    """The figure both versions must reach with the fixture prices and no usage given."""
    terraform, _ = graphs
    estimate = _estimate(terraform, pair.snapshot(tmp_path), {})
    assert estimate.totals.total_usd.quantize(Decimal("0.01")) == pair.baseline_total


def test_usage_prices_every_component(tmp_path: Path) -> None:
    """With its usage figures, every component of the realistic stack is priced."""
    graph = graph_of(REALISTIC.terraform)
    estimate = _estimate(graph, realistic_snapshot(tmp_path), REALISTIC.usage)
    assert [li for li in estimate.line_items if not li.priced] == []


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


# The load definition evaluated against both versions of the realistic stack.

type Evaluated = tuple[Evaluation, Evaluation, dict[str, str]]


@pytest.fixture(scope="module")
def evaluations(tmp_path_factory: pytest.TempPathFactory) -> Evaluated:
    prices = SnapshotPriceSource.load([realistic_snapshot(tmp_path_factory.mktemp("prices"))])
    evaluator = Evaluator(catalog(), prices, LibraryBenchmarks.load_builtin())
    defs = compile_definitions(REALISTIC_DEFINITIONS.read_text(encoding="utf-8"))
    baseline = Scenario(name="baseline", is_baseline=True)
    tf = evaluator.evaluate(parsed(REALISTIC.terraform), baseline, defs, with_sweep=False)
    an = evaluator.evaluate(parsed(REALISTIC.ansible), baseline, defs, with_sweep=False)
    rename = _ansible_names(REALISTIC, graph_of(REALISTIC.ansible))
    return tf, an, rename


def test_definition_fits_both_versions(evaluations: Evaluated) -> None:
    tf, an, _ = evaluations
    assert tf.load is not None and an.load is not None
    assert tf.load.diagnostics == [] and an.load.diagnostics == []
    assert tf.load.routing.unserved == [] and an.load.routing.unserved == []
    assert tf.load.time_of_day is not None and an.load.time_of_day is not None


def test_same_utilisation_and_first_bottleneck(evaluations: Evaluated) -> None:
    tf, an, rename = evaluations
    assert tf.load is not None and an.load is not None

    def utils(evaluation: Evaluation, name: Mapping[str, str]) -> dict[tuple[str, str], Any]:
        assert evaluation.load is not None
        return {
            (name.get(u.address, u.address), u.dimension): (
                u.demand.per_s_avg,
                u.demand.per_s_peak,
                u.util_peak,
                u.band,
                u.capacity.value if u.capacity else None,
            )
            for u in evaluation.load.utilisation
        }

    assert utils(an, rename) == utils(tf, {})
    first_tf, first_an = tf.load.bottlenecks[0], an.load.bottlenecks[0]
    assert (rename[first_an.address], first_an.dimension) == (first_tf.address, first_tf.dimension)
    assert first_an.util_peak == first_tf.util_peak
    assert first_an.saturation_scale == first_tf.saturation_scale
    assert first_tf.address.startswith("aws_instance.api[")
    assert first_tf.dimension == "cpu_ms_per_s"


def test_same_load_flow_and_priced_usage(evaluations: Evaluated) -> None:
    tf, an, rename = evaluations
    assert tf.load is not None and an.load is not None

    def hops(evaluation: Evaluation, name: Mapping[str, str]) -> set[tuple[str, str, str, float]]:
        assert evaluation.load is not None
        return {
            (name.get(h.source, h.source), name.get(h.target, h.target), h.operation, h.per_s_avg)
            for h in evaluation.load.routing.hops
        }

    assert hops(an, rename) == hops(tf, {})
    assert {rename[a]: keys for a, keys in an.load.usage.items()} == tf.load.usage
    assert _lines(an.estimate, rename) == _lines(tf.estimate, {})
    assert an.estimate.totals == tf.estimate.totals
    assert [li for li in tf.estimate.line_items if not li.priced] == []


def test_every_route_shows_in_the_load_flow(evaluations: Evaluated) -> None:
    """Each hop of the traffic route is a hop of the load flow."""
    tf, _, _ = evaluations
    assert tf.load is not None
    pairs = {
        (re.sub(r"\[\d+\]", "", h.source), re.sub(r"\[\d+\]", "", h.target), h.operation)
        for h in tf.load.routing.hops
    }
    cdn, lb, bucket = "aws_cloudfront_distribution.web", "aws_lb.edge", "aws_s3_bucket.uploads"
    api, worker, nat = "aws_instance.api", "aws_instance.worker", "aws_nat_gateway.nat"
    primary, replica = "aws_db_instance.primary", "aws_db_instance.replica"
    queue = "aws_sqs_queue.jobs"
    expected = {
        ("internet", cdn, "api_request"),
        (cdn, lb, "api_request"),
        (lb, api, "api_request"),
        ("internet", cdn, "object_get"),
        (cdn, bucket, "object_get"),
        (cdn, lb, "object_get"),
        (lb, api, "object_get"),
        (api, "aws_elasticache_cluster.cache", "cache_read"),
        (api, replica, "db_read"),
        (api, primary, "db_read"),
        (api, primary, "db_write"),
        (primary, "aws_db_instance.primary#standby", "db_write"),
        (primary, replica, "db_write"),
        (api, queue, "queue_message"),
        (queue, worker, "queue_message"),
        (worker, queue, "queue_message"),
        (worker, primary, "db_write"),
        (worker, nat, "object_get"),
        (worker, bucket, "object_put"),
        (api, bucket, "object_put"),
        (api, nat, "custom:payment_call"),
        (nat, "internet", "custom:payment_call"),
        (worker, nat, "custom:mail_send"),
        (api, "aws_cloudwatch_log_group.api", "log_bytes"),
        (worker, "aws_cloudwatch_log_group.worker", "log_bytes"),
    }
    assert expected <= pairs, sorted(expected - pairs)
