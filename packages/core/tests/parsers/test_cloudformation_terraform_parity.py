"""The same infrastructure in CloudFormation, in CDK output and in Terraform costs the same.

The two stacks of ``test_ansible_terraform_parity`` are written again as CloudFormation
templates (one JSON template; one YAML root with nested stacks, loops and a parameter file)
and as the ``cdk.out`` of a CDK app (one stack; three stacks that import each other's
exports). Every version must give the resources, links, placement, priced attributes and
estimate of the Terraform one, line by line, and the same load evaluation.

A difference is a gap in the CloudFormation path, so the fix belongs there, not here. What
may differ is listed in :data:`ROUTES` and :data:`MAY_DIFFER`, each with its reason.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from functools import cache
from pathlib import Path
from typing import Any, Final

import pytest
from support import fixture_snapshot as fixtures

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

ROUTES: Final = "aws_route"
"""CloudFormation has no routes inside a route table: each is a resource of its own, which
Terraform can write too. It is free, and only these resources and their links are extra."""

MAY_DIFFER: Final = {
    ("aws_db_instance.replica", "engine_version"): "copied from the primary, marked derived",
    ("aws_db_instance.replica", "replicate_source_db"): "Ref gives the id once deployed; linked",
}


@dataclass(frozen=True)
class Twin:
    """One stack written twice.

    Attributes:
        terraform: The Terraform fixture.
        other: The CloudFormation or CDK fixture.
        snapshot: Writes its fixture prices.
        names: Name in the other version's addresses to Terraform address.
        baseline_total: The total both reach with the fixture prices and no usage given. The light
            use worked out for it adds 0.4568: 14.6 capacity unit hours (0.02 units) 0.1168, S3
            storage 0.25, puts 0.05 and gets 0.04. Free amounts cover the logs, CloudFront and SQS.
        usage: Usage figures, by Terraform address.
    """

    terraform: Path
    other: Path
    snapshot: Callable[[Path], Path]
    names: Mapping[str, str]
    baseline_total: Decimal
    usage: Mapping[str, Mapping[str, float]]

    def to_terraform(self, address: str) -> str:
        """Map an address to the Terraform address of the same resource."""
        address, mark, part = address.partition("#")
        if address in self.names:
            return self.names[address] + mark + part
        base, bracket, index = address.partition("[")
        return self.names.get(base, base) + bracket + index + mark + part


SMALL_USAGE: Final = {
    "aws_cloudwatch_log_group.api": {"log_stored_bytes": 20.0 * 2**30},
    "aws_db_instance.primary": {"backup_stored_bytes": 50.0 * 2**30},
    "aws_elasticache_cluster.cache": {"backup_stored_bytes": 2.0 * 2**30},
    "aws_instance.api[2]": {"cpu_credit_vcpu_hours_per_month": 12.0},
    "aws_lb.edge": {"active_connections": 500.0, "bytes_processed_per_month": 100.0 * 2**30},
    "aws_s3_bucket.uploads": {"stored_bytes": 500.0 * 2**30, "get_requests_per_month": 2e6},
}
REALISTIC_USAGE: Final = {
    "aws_cloudfront_distribution.web": {
        "bytes_out_per_month": 9.0 * 2**40,
        "requests_per_month": 2.2e8,
    },
    "aws_cloudwatch_log_group.api": {"log_bytes_ingested_per_month": 60.0 * 2**30},
    "aws_db_instance.primary": {"backup_stored_bytes": 60.0 * 2**30},
    "aws_lb.edge": {"active_connections": 600.0, "bytes_processed_per_month": 2.0 * 2**40},
    "aws_s3_bucket.uploads": {"stored_bytes": 900.0 * 2**30, "put_requests_per_month": 9e5},
    "aws_sqs_queue.jobs": {"requests_per_month": 2e6},
}


def _names(prefix: str, rows: str) -> dict[str, str]:
    """Read ``<name> <terraform address>`` rows; the type of both addresses is the same."""
    out = {}
    for row in rows.strip().splitlines():
        name, terraform = row.split()
        kind = terraform.partition(".")[0]
        module, _, key = name.rpartition(".") if prefix == "cloudformation" else ("", "", name)
        out[".".join(p for p in (prefix, module, kind, key) if p)] = terraform
    return out


SMALL_CLOUDFORMATION = _names(
    "cloudformation",
    """
    Vpc                 aws_vpc.main
    PublicSubnetA       aws_subnet.public_a
    PublicSubnetB       aws_subnet.public_b
    PrivateSubnetA      aws_subnet.private_a
    PrivateSubnetB      aws_subnet.private_b
    InternetGateway     aws_internet_gateway.igw
    NatAddress          aws_eip.nat
    NatGateway          aws_nat_gateway.nat
    AlbSecurityGroup    aws_security_group.alb
    ApiSecurityGroup    aws_security_group.api
    ApiInstance0        aws_instance.api[0]
    ApiInstance1        aws_instance.api[1]
    ApiInstance2        aws_instance.api[2]
    EdgeLoadBalancer    aws_lb.edge
    ApiTargetGroup      aws_lb_target_group.api
    ApiTargetGroup      aws_lb_target_group_attachment.api
    DbSubnetGroup       aws_db_subnet_group.db
    PrimaryDatabase     aws_db_instance.primary
    Cache               aws_elasticache_cluster.cache
    UploadsBucket       aws_s3_bucket.uploads
    ApiLogGroup         aws_cloudwatch_log_group.api
    """,
)
SMALL_CDK = _names(
    "cdk",
    """
    TestStack/Vpc                     aws_vpc.main
    TestStack/Subnets/PublicA         aws_subnet.public_a
    TestStack/Subnets/PublicB         aws_subnet.public_b
    TestStack/Subnets/PrivateA        aws_subnet.private_a
    TestStack/Subnets/PrivateB        aws_subnet.private_b
    TestStack/InternetGateway         aws_internet_gateway.igw
    TestStack/Nat/Address             aws_eip.nat
    TestStack/Nat/Gateway             aws_nat_gateway.nat
    TestStack/EdgeGroup               aws_security_group.alb
    TestStack/ApiGroup                aws_security_group.api
    TestStack/Api/Server0             aws_instance.api[0]
    TestStack/Api/Server1             aws_instance.api[1]
    TestStack/Api/Server2             aws_instance.api[2]
    TestStack/Edge                    aws_lb.edge
    TestStack/Edge/ApiTargets         aws_lb_target_group.api
    TestStack/Edge/ApiTargets         aws_lb_target_group_attachment.api
    TestStack/Database/SubnetGroup    aws_db_subnet_group.db
    TestStack/Database                aws_db_instance.primary
    TestStack/Cache                   aws_elasticache_cluster.cache
    TestStack/Uploads                 aws_s3_bucket.uploads
    TestStack/ApiLogs                 aws_cloudwatch_log_group.api
    """,
)
REALISTIC_CLOUDFORMATION = _names(
    "cloudformation",
    """
    Network.Vpc                       aws_vpc.main
    Network.PublicSubnetA             aws_subnet.public_a
    Network.PublicSubnetB             aws_subnet.public_b
    Network.PrivateSubnetA            aws_subnet.private_a
    Network.PrivateSubnetB            aws_subnet.private_b
    Network.InternetGateway           aws_internet_gateway.igw
    Network.NatAddress                aws_eip.nat
    Network.NatGateway                aws_nat_gateway.nat
    Network.PublicRouteTable          aws_route_table.public
    Network.PrivateRouteTable         aws_route_table.private
    Network.PublicRouteAssociationA   aws_route_table_association.public[0]
    Network.PublicRouteAssociationB   aws_route_table_association.public[1]
    Network.PrivateRouteAssociationA  aws_route_table_association.private[0]
    Network.PrivateRouteAssociationB  aws_route_table_association.private[1]
    Security.LoadBalancerGroup        aws_security_group.alb
    Security.ApiGroup                 aws_security_group.api
    Security.WorkerGroup              aws_security_group.worker
    Security.CacheGroup               aws_security_group.cache
    Security.DatabaseGroup            aws_security_group.db
    Data.DbSubnetGroup                aws_db_subnet_group.db
    Data.PrimaryDatabase              aws_db_instance.primary
    Data.ReadReplica                  aws_db_instance.replica
    Data.CacheSubnetGroup             aws_elasticache_subnet_group.cache
    Data.Cache                        aws_elasticache_cluster.cache
    Data.UploadsBucket                aws_s3_bucket.uploads
    Data.JobsDeadLetterQueue          aws_sqs_queue.jobs_dlq
    Data.JobsQueue                    aws_sqs_queue.jobs
    ApiInstance0                      aws_instance.api[0]
    ApiInstance1                      aws_instance.api[1]
    ApiInstance2                      aws_instance.api[2]
    ApiInstance3                      aws_instance.api[3]
    WorkerInstance0                   aws_instance.worker[0]
    WorkerInstance1                   aws_instance.worker[1]
    ApiLogGroup                       aws_cloudwatch_log_group.api
    WorkerLogGroup                    aws_cloudwatch_log_group.worker
    EdgeLoadBalancer                  aws_lb.edge
    ApiTargetGroup                    aws_lb_target_group.api
    ApiTargetGroup                    aws_lb_target_group_attachment.api
    HttpsListener                     aws_lb_listener.https
    Cdn                               aws_cloudfront_distribution.web
    """,
)
REALISTIC_CDK = _names(
    "cdk",
    """
    ShopNetwork/Vpc                                       aws_vpc.main
    ShopNetwork/Vpc/PublicSubnet1/Subnet                  aws_subnet.public_a
    ShopNetwork/Vpc/PublicSubnet2/Subnet                  aws_subnet.public_b
    ShopNetwork/Vpc/PrivateSubnet1/Subnet                 aws_subnet.private_a
    ShopNetwork/Vpc/PrivateSubnet2/Subnet                 aws_subnet.private_b
    ShopNetwork/Vpc/IGW                                   aws_internet_gateway.igw
    ShopNetwork/Vpc/PublicSubnet1/EIP                     aws_eip.nat
    ShopNetwork/Vpc/PublicSubnet1/NATGateway              aws_nat_gateway.nat
    ShopNetwork/Vpc/PublicRouteTable                      aws_route_table.public
    ShopNetwork/Vpc/PrivateRouteTable                     aws_route_table.private
    ShopNetwork/Vpc/PublicSubnet1/RouteTableAssociation   aws_route_table_association.public[0]
    ShopNetwork/Vpc/PublicSubnet2/RouteTableAssociation   aws_route_table_association.public[1]
    ShopNetwork/Vpc/PrivateSubnet1/RouteTableAssociation  aws_route_table_association.private[0]
    ShopNetwork/Vpc/PrivateSubnet2/RouteTableAssociation  aws_route_table_association.private[1]
    ShopNetwork/LoadBalancerGroup                         aws_security_group.alb
    ShopNetwork/ApiGroup                                  aws_security_group.api
    ShopNetwork/WorkerGroup                               aws_security_group.worker
    ShopNetwork/CacheGroup                                aws_security_group.cache
    ShopNetwork/DatabaseGroup                             aws_security_group.db
    ShopData/DatabaseSubnets                              aws_db_subnet_group.db
    ShopData/Database                                     aws_db_instance.primary
    ShopData/Replica                                      aws_db_instance.replica
    ShopData/CacheSubnets                                 aws_elasticache_subnet_group.cache
    ShopData/Cache                                        aws_elasticache_cluster.cache
    ShopData/Uploads                                      aws_s3_bucket.uploads
    ShopData/JobsDeadLetters                              aws_sqs_queue.jobs_dlq
    ShopData/Jobs                                         aws_sqs_queue.jobs
    ShopApp/Api/Server0                                   aws_instance.api[0]
    ShopApp/Api/Server1                                   aws_instance.api[1]
    ShopApp/Api/Server2                                   aws_instance.api[2]
    ShopApp/Api/Server3                                   aws_instance.api[3]
    ShopApp/Worker/Server0                                aws_instance.worker[0]
    ShopApp/Worker/Server1                                aws_instance.worker[1]
    ShopApp/Api/Logs                                      aws_cloudwatch_log_group.api
    ShopApp/Worker/Logs                                   aws_cloudwatch_log_group.worker
    ShopApp/Edge                                          aws_lb.edge
    ShopApp/Edge/Https/ApiGroup                           aws_lb_target_group.api
    ShopApp/Edge/Https/ApiGroup                           aws_lb_target_group_attachment.api
    ShopApp/Edge/Https                                    aws_lb_listener.https
    ShopApp/Cdn                                           aws_cloudfront_distribution.web
    """,
)


def _small(other: Path, names: Mapping[str, str]) -> Twin:
    return Twin(
        fixtures.TEST_STACK_TERRAFORM,
        other,
        fixtures.parity_snapshot,
        names,
        Decimal("371.49"),
        SMALL_USAGE,
    )


def _realistic(other: Path, names: Mapping[str, str]) -> Twin:
    return Twin(
        fixtures.REALISTIC_TERRAFORM,
        other,
        fixtures.realistic_snapshot,
        names,
        Decimal("1255.93"),
        REALISTIC_USAGE,
    )


REALISTIC: Final = {
    "cloudformation": _realistic(fixtures.REALISTIC_CLOUDFORMATION, REALISTIC_CLOUDFORMATION),
    "cdk": _realistic(fixtures.REALISTIC_CDK, REALISTIC_CDK),
}
TWINS: Final = {
    "cloudformation-small": _small(fixtures.TEST_STACK_CLOUDFORMATION, SMALL_CLOUDFORMATION),
    "cdk-small": _small(fixtures.TEST_STACK_CDK, SMALL_CDK),
    **{f"{name}-realistic": twin for name, twin in REALISTIC.items()},
}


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


type Compared = tuple[Twin, StackGraph, StackGraph, dict[str, str]]


@pytest.fixture(params=sorted(TWINS), scope="module")
def compared(request: pytest.FixtureRequest) -> Compared:
    twin = TWINS[request.param]
    other = graph_of(twin.other)
    return twin, graph_of(twin.terraform), other, _renames(twin, other)


def _renames(twin: Twin, graph: StackGraph) -> dict[str, str]:
    """Return the Terraform address of every resource but the extra routes."""
    return {a: twin.to_terraform(a) for a, r in graph.resources.items() if r.type != ROUTES}


def _value(attr: AttrValue | None, rename: Mapping[str, str]) -> object:
    if attr is None:
        return "<absent>"
    if attr.is_unknown:
        return "<unknown>"
    return _translate(attr.value, rename)


def _translate(value: object, rename: Mapping[str, str]) -> object:
    if isinstance(value, str):
        return rename.get(value, value)
    return [_translate(v, rename) for v in value] if isinstance(value, list) else value


def _without_cdk_tags(value: object) -> object:
    """Leave out the tags CDK puts on subnets itself."""
    if not isinstance(value, dict):
        return value
    left = {k: v for k, v in value.items() if not k.startswith("aws-cdk:")}
    return left or "<absent>"


def test_nothing_is_warned_about_or_left_unknown(compared: Compared) -> None:
    twin, *_ = compared
    stack = parsed(twin.other)
    assert stack.warnings == []
    assert stack.unknowns == []


def test_same_resources(compared: Compared) -> None:
    _, terraform, other, rename = compared
    assert len(set(rename.values())) == len(rename)
    got = {rename[a]: other.resources[a].type for a in rename}
    assert got == {a: r.type for a, r in terraform.resources.items()}


def test_same_links(compared: Compared) -> None:
    _, terraform, other, rename = compared

    def links(graph: StackGraph, name: Mapping[str, str]) -> set[tuple[str, str, str, str]]:
        return {
            (name.get(e.source, e.source), name.get(e.target, e.target), e.kind, e.attribute or "")
            for e in graph.edges
            # A route inside a table links the table; a route of its own links itself.
            if e.attribute != "route" and graph.resources[e.source].type != ROUTES
        }

    assert links(other, rename) == links(terraform, {})


def test_same_placement(compared: Compared) -> None:
    _, terraform, other, rename = compared
    for address, name in rename.items():
        mine, theirs = other.resources[address].placement, terraform.resources[name].placement
        for key in ("region", "zone", "network_id", "subnet_id"):
            got, want = _value(getattr(mine, key), rename), _value(getattr(theirs, key), {})
            if other.resources[address].type == "aws_lb_target_group_attachment":
                continue  # declared inside the target group, so its network is known here
            assert got == want, f"{address} placement.{key}"


def test_same_priced_attributes(compared: Compared) -> None:
    _, terraform, other, rename = compared
    for address, name in rename.items():
        mine, theirs = other.resources[address].attributes, terraform.resources[name].attributes
        for key in sorted((set(mine) | set(theirs)) & priced_attributes()):
            if (name, key) in MAY_DIFFER:
                continue
            got = _without_cdk_tags(_value(mine.get(key), rename))
            assert got == _value(theirs.get(key), {}), f"{address}.{key}"


def _estimate(
    graph: StackGraph, prices: Path, usage: Mapping[str, Mapping[str, float]]
) -> Estimate:
    engine = EstimateEngine(catalog(), SnapshotPriceSource.load([prices]))
    return engine.estimate(graph, usage, PricingAdjustments())


def _renamed(text: str, name: Mapping[str, str]) -> str:
    for address in sorted(name, key=len, reverse=True):
        text = text.replace(address, name[address])
    return text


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
def test_same_estimate(compared: Compared, tmp_path: Path, with_usage: bool) -> None:
    twin, terraform, other, rename = compared
    prices = twin.snapshot(tmp_path)
    usage = twin.usage if with_usage else {}
    back = {v: k for k, v in rename.items()}
    want = _estimate(terraform, prices, usage)
    got = _estimate(other, prices, {back[a]: u for a, u in usage.items()})

    assert _lines(got, rename) == _lines(want, {})
    assert got.totals == want.totals
    assert got.range_usd == want.range_usd
    states = {rename[a]: s for a, s in got.resource_states.items() if a in rename}
    assert states == dict(want.resource_states)
    if not with_usage:
        assert got.totals.total_usd.quantize(Decimal("0.01")) == twin.baseline_total


@pytest.mark.parametrize("version", sorted(REALISTIC))
def test_same_load(version: str, tmp_path: Path) -> None:
    """One load definition gives both versions the same hops, utilisation and priced usage."""
    twin = REALISTIC[version]
    prices = SnapshotPriceSource.load([twin.snapshot(tmp_path)])
    evaluator = Evaluator(catalog(), prices, LibraryBenchmarks.load_builtin())
    defs = compile_definitions(fixtures.REALISTIC_DEFINITIONS.read_text(encoding="utf-8"))
    baseline = Scenario(name="baseline", is_baseline=True)
    want = evaluator.evaluate(parsed(twin.terraform), baseline, defs, with_sweep=False)
    got = evaluator.evaluate(parsed(twin.other), baseline, defs, with_sweep=False)
    rename = _renames(twin, graph_of(twin.other))

    assert _load(got, rename) == _load(want, {})
    assert _lines(got.estimate, rename) == _lines(want.estimate, {})
    assert got.estimate.totals == want.estimate.totals


def _load(evaluation: Evaluation, name: Mapping[str, str]) -> dict[str, Any]:
    load = evaluation.load
    assert load is not None
    assert load.diagnostics == []
    first = load.bottlenecks[0]
    return {
        "hops": {
            (name.get(h.source, h.source), name.get(h.target, h.target), h.operation, h.per_s_avg)
            for h in load.routing.hops
        },
        "utilisation": {
            (name.get(u.address, u.address), u.dimension): (
                u.demand.per_s_avg,
                u.util_peak,
                u.band,
                u.capacity.value if u.capacity else None,
            )
            for u in load.utilisation
        },
        # Added up in the order of the addresses, so the last digit may differ.
        "usage": {
            (name.get(a, a), k): f"{v:.12g}"
            for a, keys in load.usage.items()
            for k, v in keys.items()
        },
        "first": (name.get(first.address, first.address), first.dimension, first.util_peak),
    }
