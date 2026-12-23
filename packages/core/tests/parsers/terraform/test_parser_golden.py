"""Golden tests: each fixture stack parses to its reviewed ``expected.parsed.json``.

Goldens are stored as indented JSON so a change reads as a normal diff. Regenerate with
``pytest --update-golden`` and review every changed line against the ``.tf`` sources.
"""

import json
import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest

from stackweight.models.graph import Edge, EdgeKind
from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import builtin_assumptions
from stackweight.parsers.terraform.parser import TerraformParser

FIX = Path(__file__).parents[2] / "fixtures" / "stacks" / "terraform"
FIXED = datetime(2026, 12, 1, tzinfo=UTC)
GOLDEN = "expected.parsed.json"
GOLDENS = "expected.*.json"  # every golden file kept next to a fixture stack
CASES = [
    "aws_dating_app",
    "aws_realistic",
    "aws_test_stack",
    "azure_web",
    "gcp_gke",
    *sorted(f"edge_cases/{p.name}" for p in (FIX / "edge_cases").iterdir() if p.is_dir()),
]


def parse_fixture(name: str, tmp_path: Path, options: ParseOptions | None = None) -> ParsedStack:
    """Copy a fixture without its golden files and parse it with a fixed clock."""
    work = tmp_path / "stack"
    shutil.copytree(FIX / name, work, ignore=shutil.ignore_patterns(GOLDENS))
    parser = TerraformParser(clock=lambda: FIXED, catalog_assumptions=builtin_assumptions())
    stack = parser.parse(work, options or ParseOptions())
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


def test_reference_edges(aws_stack: ParsedStack) -> None:
    assert (
        Edge(
            source="aws_instance.api[0]",
            target="aws_subnet.private_a",
            kind=EdgeKind.REFERENCE,
            attribute="subnet_id",
        )
        in aws_stack.edges
    )


def test_known_conditional_branch_only(aws_stack: ParsedStack) -> None:
    targets = {e.target for e in aws_stack.edges if e.source == "aws_instance.api[1]"}
    assert "aws_subnet.private_b" in targets and "aws_subnet.private_a" not in targets


def test_instances_spread_over_two_zones(aws_stack: ParsedStack) -> None:
    zones = [aws_stack.resource(f"aws_instance.api[{i}]").placement.zone.value for i in range(3)]
    assert zones == ["eu-west-1a", "eu-west-1b", "eu-west-1a"]


def test_child_module_inherits_provider_region(aws_stack: ParsedStack) -> None:
    group = aws_stack.resource('module.logs.aws_cloudwatch_log_group.this["api"]')
    assert group.placement.region.value == "eu-west-1"
    assert group.attributes["name"].value == "/dating-prod/api"
    assert group.attributes["retention_in_days"].value == 30


def test_variable_sources(aws_stack: ParsedStack) -> None:
    db = aws_stack.resource("aws_db_instance.main")
    assert db.attributes["instance_class"].value == "db.t3.medium"
    assert db.attributes["allocated_storage"].source.value == "variable"
    api = aws_stack.resource("aws_instance.api[0]")
    assert api.attributes["instance_type"].source.value == "variable"
    assert api.attributes["root_block_device"].source.value == "code"


def test_unknown_count_yields_placeholder_instance(tmp_path: Path) -> None:
    stack = parse_fixture("edge_cases/unknown_count", tmp_path)
    assert [r.address for r in stack.resources] == ["aws_instance.api[*]"]
    record = next(u for u in stack.unknowns if u.attribute == "count")
    assert record.fillable and record.variable == "instance_count"


def test_override_fills_unknown_count(tmp_path: Path) -> None:
    options = ParseOptions(var_overrides={"instance_count": 2})
    stack = parse_fixture("edge_cases/unknown_count", tmp_path, options)
    assert [r.address for r in stack.resources] == ["aws_instance.api[0]", "aws_instance.api[1]"]
    assert stack.unknowns == []
    assert stack.resource("aws_instance.api[1]").attributes["tags"].value == {"Name": "api-1"}


def test_reference_cycle_warns_and_keeps_resources(tmp_path: Path) -> None:
    stack = parse_fixture("edge_cases/reference_cycle", tmp_path)
    assert [w.code for w in stack.warnings] == ["reference_cycle", "reference_cycle"]
    assert {r.address for r in stack.resources} == {
        "aws_security_group.back",
        "aws_security_group.front",
    }


def test_catalog_assumption_marks_attribute_assumed(tmp_path: Path) -> None:
    stack = parse_fixture("edge_cases/assumed_data_sources", tmp_path)
    subnet = stack.resource("aws_subnet.a")
    assert subnet.attributes["availability_zone"].value == "us-east-2b"
    assert subnet.attributes["availability_zone"].source.value == "assumed"
    assert subnet.attributes["availability_zone"].reason.startswith(
        "catalog assumption for aws_availability_zones: "
    )
    assert subnet.placement.zone.value == "us-east-2b"
    data = stack.resource("data.aws_availability_zones.available")
    assert data.mode == "data" and data.attributes["names"].source.value == "assumed"
    queue = stack.resource("aws_sqs_queue.jobs")
    assert queue.attributes["name"].value == "jobs-us-east-2"
    assert queue.attributes["name"].source.value == "assumed"


def test_assumption_turned_off_leaves_attribute_unknown(tmp_path: Path) -> None:
    stack = parse_fixture("edge_cases/assumed_data_sources", tmp_path)
    zone = stack.resource("aws_subnet.b").attributes["availability_zone"]
    assert zone.is_unknown
    assert zone.reason == (
        "data source requires live lookup: aws_availability_zones "
        "(configuration sets exclude_names)"
    )


def test_region_without_assumed_zones_stays_unknown(tmp_path: Path) -> None:
    stack = parse_fixture("edge_cases/data_sources", tmp_path)
    zone = stack.resource("aws_subnet.a").attributes["availability_zone"]
    assert zone.is_unknown
    assert zone.reason == (
        "data source requires live lookup: aws_availability_zones "
        "(no assumed values for region us-east-1)"
    )


def test_parser_without_assumptions_assumes_nothing(tmp_path: Path) -> None:
    work = tmp_path / "stack"
    shutil.copytree(
        FIX / "edge_cases/assumed_data_sources", work, ignore=shutil.ignore_patterns(GOLDENS)
    )
    stack = TerraformParser().parse(work, ParseOptions())
    zone = stack.resource("aws_subnet.a").attributes["availability_zone"]
    assert zone.reason == "data source requires live lookup: aws_availability_zones"


def test_workspace_option(tmp_path: Path) -> None:
    (tmp_path / "main.tf").write_text(
        'provider "aws" {\n  region = "us-east-1"\n}\n'
        'resource "aws_sqs_queue" "q" {\n  name = "q-${terraform.workspace}"\n}\n'
    )
    stack = TerraformParser().parse(tmp_path, ParseOptions(workspace="blue"))
    assert stack.resource("aws_sqs_queue.q").attributes["name"].value == "q-blue"
    assert stack.stack_kind == "terraform" and TerraformParser.kind == "terraform"


def test_parse_root_inside_larger_stack(tmp_path: Path) -> None:
    (tmp_path / "shared").mkdir()
    (tmp_path / "shared" / "main.tf").write_text(
        'resource "aws_sqs_queue" "shared" {\n  name = file("${path.module}/name.txt")\n}\n'
    )
    (tmp_path / "shared" / "name.txt").write_text("shared-queue")
    (tmp_path / "infra").mkdir()
    (tmp_path / "infra" / "main.tf").write_text(
        'provider "aws" {\n  region = "us-east-1"\n}\n'
        'module "shared" {\n  source = "../shared"\n}\n'
    )
    stack = TerraformParser().parse_root(tmp_path / "infra", tmp_path, ParseOptions())
    queue = stack.resource("module.shared.aws_sqs_queue.shared")
    assert queue.attributes["name"].value == "shared-queue"
    assert queue.source_ref is not None and queue.source_ref.file == "shared/main.tf"


def test_module_inputs_and_errors(tmp_path: Path) -> None:
    (tmp_path / "m").mkdir()
    (tmp_path / "m" / "main.tf").write_text(
        'variable "size" {\n  type = number\n}\nvariable "name" {}\n'
        'resource "aws_ebs_volume" "v" {\n  size = var.size\n  availability_zone = var.name\n}\n'
    )
    (tmp_path / "main.tf").write_text(
        'provider "aws" {\n  region = "us-east-1"\n}\n'
        'module "bad_type" {\n  source = "./m"\n  size = "big"\n}\n'
        'module "dynamic_source" {\n  source = var.where\n}\n'
        'output "x" {\n  value = module.bad_type.nothing\n}\n'
    )
    stack = TerraformParser().parse(tmp_path, ParseOptions())
    volume = stack.resource("module.bad_type.aws_ebs_volume.v")
    assert volume.attributes["size"].is_unknown
    assert "variable size" in (volume.attributes["size"].reason or "")
    zone = volume.attributes["availability_zone"]
    assert zone.reason == "module input not set: module.bad_type.var.name"
    sources = [u for u in stack.unknowns if u.attribute == "source"]
    assert sources[0].address == "module.dynamic_source"
    assert sources[0].reason == "module source must be a literal string"
