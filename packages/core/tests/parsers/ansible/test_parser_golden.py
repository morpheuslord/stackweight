"""Golden tests: each Ansible fixture parses to its reviewed ``expected.parsed.json``.

Goldens are indented JSON so a change reads as a normal diff. Regenerate with
``pytest --update-golden`` and review every changed line against the playbooks.
"""

import json
import shutil
from collections import Counter
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from support.fixture_snapshot import parity_snapshot

from stackweight.catalog.loader import Catalog
from stackweight.estimate.adjustments import PricingAdjustments
from stackweight.estimate.engine import EstimateEngine
from stackweight.graph.build import build_graph
from stackweight.graph.grouping import group_tree
from stackweight.models.graph import Edge, EdgeKind
from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.values import Source
from stackweight.parsers.ansible.parser import AnsibleParser, slug
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import StackParser, parse_stack
from stackweight.pricing.snapshot_source import SnapshotPriceSource

STACKS = Path(__file__).parents[2] / "fixtures" / "stacks"
FIX = STACKS / "ansible"
FIXED = datetime(2026, 12, 1, tzinfo=UTC)
GOLDEN = "expected.parsed.json"
CASES = [
    "aws_dating_app",
    "aws_realistic",
    "aws_test_stack",
    "aws_web_alb",
    "azure_vm",
    "gcp_instance",
    *sorted(f"edge_cases/{p.name}" for p in (FIX / "edge_cases").iterdir() if p.is_dir()),
]

# Terraform's aws_cloudfront_origin_access_control has no Ansible module in amazon.aws or
# community.aws, so the Ansible version of the dating app cannot create it.
NO_ANSIBLE_MODULE = {"aws_cloudfront_origin_access_control"}


def parse_fixture(name: str, tmp_path: Path, options: ParseOptions | None = None) -> ParsedStack:
    """Copy a fixture without its golden file and parse it with a fixed clock."""
    work = tmp_path / "stack"
    shutil.copytree(FIX / name, work, ignore=shutil.ignore_patterns(GOLDEN))
    stack = StackParser(clock=lambda: FIXED).parse(work, options or ParseOptions())
    return stack.model_copy(update={"created_at": FIXED, "tool_version": "test"})


@pytest.mark.parametrize("name", CASES)
def test_golden(name: str, tmp_path: Path, request: pytest.FixtureRequest) -> None:
    got = parse_fixture(name, tmp_path)
    data = json.loads(got.to_canonical_json())
    golden = FIX / name / GOLDEN
    if request.config.getoption("--update-golden"):
        golden.write_text(json.dumps(data, indent=2, sort_keys=True, ensure_ascii=False) + "\n")
    expected = json.loads(golden.read_text(encoding="utf-8"))
    assert data == expected
    assert ParsedStack.model_validate(expected).to_canonical_json() == got.to_canonical_json()


@pytest.fixture
def aws_stack(tmp_path: Path) -> ParsedStack:
    return parse_fixture("aws_dating_app", tmp_path)


def test_ansible_and_terraform_dating_app_same_types(aws_stack: ParsedStack) -> None:
    terraform = json.loads((STACKS / "terraform" / "aws_dating_app" / GOLDEN).read_text())
    tf_types = Counter(
        (r["type"], r["mode"]) for r in terraform["resources"] if r["type"] not in NO_ANSIBLE_MODULE
    )
    ansible_types = Counter((r.type, r.mode) for r in aws_stack.resources)
    assert ansible_types == tf_types


def test_mixed_stack_merges_without_collisions() -> None:
    s = parse_stack(FIX / "edge_cases/mixed", ParseOptions())
    assert s.stack_kind == "mixed" and len({r.address for r in s.resources}) == len(s.resources)
    assert any(r.address.startswith("ansible.") for r in s.resources)
    assert {"aws_instance.api", "ansible.site.api.aws_instance"} <= {r.address for r in s.resources}


def test_reference_edges_follow_registered_results(aws_stack: ParsedStack) -> None:
    edge = Edge(
        source="ansible.site.api_servers.aws_instance[1]",
        target="ansible.site.create_subnets.aws_subnet[3]",
        kind=EdgeKind.REFERENCE,
        attribute="subnet_id",
    )
    assert edge in aws_stack.edges
    db_edges = {(e.target, e.attribute) for e in aws_stack.edges if "database" in e.source}
    assert ("ansible.site.db_subnet_group.aws_db_subnet_group", "db_subnet_group_name") in db_edges


def test_instances_take_zone_and_network_from_their_subnet(aws_stack: ParsedStack) -> None:
    zones = [
        aws_stack.resource(f"ansible.site.api_servers.aws_instance[{i}]").placement.zone.value
        for i in range(3)
    ]
    assert zones == ["eu-west-1a", "eu-west-1b", "eu-west-1a"]
    first = aws_stack.resource("ansible.site.api_servers.aws_instance[0]").placement
    assert first.subnet_id.source is Source.DERIVED
    assert first.network_id.value == "ansible.site.create_vpc.aws_vpc"


def test_role_params_beat_role_defaults(aws_stack: ParsedStack) -> None:
    group = aws_stack.resource("ansible.site.log_groups.aws_cloudwatch_log_group[0]")
    assert group.attributes["name"].value == "/dating-prod/api"
    assert group.attributes["retention_in_days"].value == 30
    assert group.placement.region.value == "eu-west-1"


def test_vault_file_and_unset_variable(aws_stack: ParsedStack) -> None:
    assert [w.code for w in aws_stack.warnings] == ["ansible_vault_file"]
    fillable = [u for u in aws_stack.unknowns if u.fillable and u.address is None]
    assert [u.variable for u in fillable] == ["media_retention_days"]
    assert aws_stack.inventory.config_tasks == 3


def test_extra_vars_fill_unknowns(tmp_path: Path) -> None:
    options = ParseOptions(extra_vars={"media_retention_days": 90, "environment": "dev"})
    stack = parse_fixture("aws_dating_app", tmp_path, options)
    assert not any(u.fillable for u in stack.unknowns)
    bucket = stack.resource("ansible.site.media_bucket.aws_s3_bucket")
    assert bucket.attributes["bucket"].value == "dating-dev-media"


def test_azure_names_link_resources(tmp_path: Path) -> None:
    stack = parse_fixture("azure_vm", tmp_path)
    vm = stack.resource("ansible.site.web_servers.azurerm_linux_virtual_machine[0]")
    assert vm.placement.region.value == "westeurope"
    assert vm.placement.region.source is Source.DERIVED
    assert vm.placement.subnet_id.value == "ansible.site.web_subnet.azurerm_subnet"
    database = stack.resource("ansible.site.database.azurerm_postgresql_flexible_server")
    assert database.attributes["storage_mb"].value == 65536


def test_parser_on_its_own(tmp_path: Path) -> None:
    shutil.copytree(FIX / "gcp_instance", tmp_path / "s", ignore=shutil.ignore_patterns(GOLDEN))
    stack = AnsibleParser(clock=lambda: FIXED).parse(tmp_path / "s", ParseOptions())
    assert stack.stack_kind == "ansible" and stack.created_at == FIXED
    pool = stack.resource("ansible.site.node_pool.google_container_node_pool")
    assert pool.attributes["node_count"].value == 2


@pytest.mark.parametrize(
    ("text", "expected"),
    [("Create VPC", "create_vpc"), ("  ", "task"), ("A/B -- c", "a_b_c"), ("x" * 80, "x" * 64)],
)
def test_slug(text: str, expected: str) -> None:
    assert slug(text) == expected


def test_web_alb_stack_keeps_instances_and_flags_its_missing_target_group(
    tmp_path: Path,
) -> None:
    """The first Ansible test stack: two web servers, a database server, a bucket and an ALB.

    Every instance and the bucket must reach the graph and the diagram groups, priced with
    the fixture prices; the listener forwards to a target group that no task creates, which
    is reported instead of silently dropped. The subnet id is a literal cloud id, so it is
    an existing subnet and not reported.
    """
    stack = parse_fixture("aws_web_alb", tmp_path)
    catalog = Catalog.load_builtin()
    graph = build_graph(stack, catalog)
    types = Counter(r.type for r in graph.resources.values() if r.derived_from is None)
    assert types == {
        "aws_instance": 3,
        "aws_s3_bucket": 1,
        "aws_lb": 1,
        "aws_lb_listener": 1,
    }
    sizes = {
        a: r.attributes["instance_type"].value
        for a, r in graph.resources.items()
        if r.type == "aws_instance"
    }
    assert sizes == {
        "ansible.provision.database_server.aws_instance": "r6g.large",
        "ansible.provision.web_servers.aws_instance[0]": "t3.small",
        "ansible.provision.web_servers.aws_instance[1]": "t3.small",
    }
    grouped = set()
    pending = list(group_tree(graph))
    while pending:
        node = pending.pop()
        grouped.update(node.members)
        pending.extend(node.children)
    assert grouped == set(graph.resources)
    [warning] = stack.warnings
    assert warning.code == "ansible_reference_not_found"
    assert "'ansible-test-web'" in warning.message

    prices = SnapshotPriceSource.load([parity_snapshot(tmp_path)])
    estimate = EstimateEngine(catalog, prices).estimate(graph, {}, PricingAdjustments())
    hours = {
        li.address: li.monthly_usd
        for li in estimate.line_items
        if li.component_id == "instance_hours"
    }
    assert hours == {
        "ansible.provision.database_server.aws_instance": Decimal("51.10"),
        "ansible.provision.web_servers.aws_instance[0]": Decimal("16.79"),
        "ansible.provision.web_servers.aws_instance[1]": Decimal("16.79"),
    }


def test_registered_result_names_the_module_resource_not_its_children(tmp_path: Path) -> None:
    stack = parse_fixture("aws_realistic", tmp_path)
    cdn = "ansible.site.cdn_distribution.aws_cloudfront_distribution"
    targets = {e.target for e in stack.edges if e.source == cdn and e.attribute == "origin"}
    assert targets == {
        "ansible.site.edge_load_balancer.aws_lb",
        "ansible.site.uploads_bucket.aws_s3_bucket",
    }
    listener = next(r for r in stack.resources if r.type == "aws_lb_listener")
    assert listener.placement.zone.reason == "not set"
    assert listener.placement.subnet_id.reason == "not set"
    assert listener.placement.region.value == "ap-south-1"


def test_read_replica_queue_and_cache_subnet_group_are_linked(tmp_path: Path) -> None:
    stack = parse_fixture("aws_realistic", tmp_path)
    edges = {(e.source.split(".")[2], e.target.split(".")[2], e.attribute) for e in stack.edges}
    assert ("read_replica", "primary_database", "replicate_source_db") in edges
    assert ("jobs_queue", "jobs_dead_letter_queue", "redrive_policy") in edges
    assert ("cache", "cache_subnet_group", "subnet_group_name") in edges
