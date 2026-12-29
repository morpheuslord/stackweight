"""Stack registry: detection, one parser run per root, and merging into one ParsedStack."""

import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest

from stackweight.ingest.archive import ExtractionResult, SkippedEntry
from stackweight.models.graph import Edge, EdgeKind
from stackweight.models.parsed_stack import InventoryStats, ParsedStack
from stackweight.models.resource import Placement, Resource
from stackweight.models.values import AttrValue, Source
from stackweight.parsers.base import ParseOptions, RootParse
from stackweight.parsers.errors import StackNotFound
from stackweight.parsers.registry import StackParser, _rename, apply_extraction, parse_stack
from stackweight.parsers.terraform.parser import TerraformParser

FIX = Path(__file__).parents[1] / "fixtures" / "stacks" / "terraform"
FIXED = datetime(2026, 12, 1, tzinfo=UTC)

QUEUE = 'provider "aws" {\n  region = "us-east-1"\n}\n'


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def queue_root(path: Path, name: str = "q") -> None:
    write(
        path / "main.tf",
        QUEUE
        + 'variable "env" {\n  default = "dev"\n}\n'
        + f'resource "aws_sqs_queue" "{name}" {{\n  name = "q-${{var.env}}"\n}}\n'
        + f'resource "aws_sqs_queue" "dlq" {{\n  name = aws_sqs_queue.{name}.name\n}}\n',
    )


def test_single_terraform_root_keeps_terraform_addresses(tmp_path: Path) -> None:
    shutil.copytree(FIX / "aws_dating_app", tmp_path / "s")
    got = StackParser(clock=lambda: FIXED).parse(tmp_path / "s", ParseOptions())
    direct = TerraformParser(clock=lambda: FIXED).parse(tmp_path / "s", ParseOptions())
    assert got.stack_kind == "terraform" and got.created_at == FIXED
    assert [r.address for r in got.resources] == [r.address for r in direct.resources]
    assert got.edges == direct.edges and got.unknowns == direct.unknowns
    assert got.inventory.files_parsed == direct.inventory.files_parsed


def test_root_in_subdirectory_reads_files_relative_to_stack(tmp_path: Path) -> None:
    queue_root(tmp_path / "infra")
    stack = parse_stack(tmp_path, ParseOptions())
    queue = stack.resource("aws_sqs_queue.q")
    assert queue.source_ref is not None and queue.source_ref.file == "infra/main.tf"


def test_several_terraform_roots_never_collide(tmp_path: Path) -> None:
    queue_root(tmp_path / "envs" / "prod")
    queue_root(tmp_path / "envs" / "dev")
    stack = parse_stack(tmp_path, ParseOptions())
    addresses = [r.address for r in stack.resources]
    assert addresses == [
        "envs/dev:aws_sqs_queue.dlq",
        "envs/dev:aws_sqs_queue.q",
        "envs/prod:aws_sqs_queue.dlq",
        "envs/prod:aws_sqs_queue.q",
    ]
    assert {(e.source, e.target) for e in stack.edges} == {
        ("envs/dev:aws_sqs_queue.dlq", "envs/dev:aws_sqs_queue.q"),
        ("envs/prod:aws_sqs_queue.dlq", "envs/prod:aws_sqs_queue.q"),
    }


def test_top_level_root_beside_another_root_uses_dot(tmp_path: Path) -> None:
    queue_root(tmp_path)
    queue_root(tmp_path / "other", name="o")
    stack = parse_stack(tmp_path, ParseOptions())
    assert ".:aws_sqs_queue.q" in {r.address for r in stack.resources}
    assert "other:aws_sqs_queue.o" in {r.address for r in stack.resources}


def test_unknown_addresses_are_prefixed(tmp_path: Path) -> None:
    for name in ("a", "b"):
        write(
            tmp_path / name / "main.tf",
            QUEUE + 'variable "n" {}\nresource "aws_sqs_queue" "q" {\n  name = var.n\n}\n',
        )
    stack = parse_stack(tmp_path, ParseOptions())
    addressed = sorted(u.address for u in stack.unknowns if u.address)
    assert addressed == ["a:aws_sqs_queue.q", "b:aws_sqs_queue.q"]
    assert len([u for u in stack.unknowns if u.address is None]) == 1  # same variable, deduped


def test_shared_module_file_counts_once(tmp_path: Path) -> None:
    write(tmp_path / "shared" / "main.tf", 'resource "aws_sqs_queue" "s" {\n  name = "s"\n}\n')
    for name in ("a", "b"):
        write(tmp_path / name / "main.tf", QUEUE + 'module "s" {\n  source = "../shared"\n}\n')
    stack = parse_stack(tmp_path, ParseOptions())
    assert stack.inventory.files_total == 3
    assert stack.inventory.files_parsed == 3
    assert stack.inventory.files_skipped == 0
    assert {r.address for r in stack.resources} == {
        "a:module.s.aws_sqs_queue.s",
        "b:module.s.aws_sqs_queue.s",
    }


def test_empty_stack_raises(tmp_path: Path) -> None:
    write(tmp_path / "README.md", "nothing")
    with pytest.raises(StackNotFound, match="no infrastructure code found"):
        parse_stack(tmp_path, ParseOptions())


def test_var_file_inside_stack_is_applied(tmp_path: Path) -> None:
    queue_root(tmp_path / "infra")
    write(tmp_path / "infra" / "env" / "prod.tfvars", 'env = "prod"\n')
    stack = parse_stack(tmp_path, ParseOptions(var_files=[Path("env/prod.tfvars")]))
    assert stack.resource("aws_sqs_queue.q").attributes["name"].value == "q-prod"
    assert stack.warnings == []


def test_relative_var_file_leaving_stack_is_refused(tmp_path: Path) -> None:
    queue_root(tmp_path / "stack")
    write(tmp_path / "outside.tfvars", 'env = "leak"\n')
    stack = parse_stack(tmp_path / "stack", ParseOptions(var_files=[Path("../outside.tfvars")]))
    assert stack.resource("aws_sqs_queue.q").attributes["name"].value == "q-dev"
    assert [w.code for w in stack.warnings] == ["var_file_outside_stack"]


def test_absolute_var_file_outside_needs_permission(tmp_path: Path) -> None:
    queue_root(tmp_path / "stack")
    outside = write(tmp_path / "prod.tfvars", 'env = "prod"\n')
    options = ParseOptions(var_files=[outside])
    refused = parse_stack(tmp_path / "stack", options)
    assert refused.resource("aws_sqs_queue.q").attributes["name"].value == "q-dev"
    assert [w.code for w in refused.warnings] == ["var_file_outside_stack"]
    allowed = parse_stack(tmp_path / "stack", options, allow_external_var_files=True)
    assert allowed.resource("aws_sqs_queue.q").attributes["name"].value == "q-prod"
    assert allowed.warnings == []


def test_symlinked_var_file_leaving_stack_is_refused(tmp_path: Path) -> None:
    queue_root(tmp_path / "stack")
    outside = write(tmp_path / "prod.tfvars", 'env = "prod"\n')
    (tmp_path / "stack" / "link.tfvars").symlink_to(outside)
    stack = parse_stack(tmp_path / "stack", ParseOptions(var_files=[Path("link.tfvars")]))
    assert stack.resource("aws_sqs_queue.q").attributes["name"].value == "q-dev"
    assert [w.code for w in stack.warnings] == ["var_file_outside_stack"]


def test_missing_var_file_warns(tmp_path: Path) -> None:
    queue_root(tmp_path)
    stack = parse_stack(tmp_path, ParseOptions(var_files=[Path("nope.tfvars")]))
    assert [w.code for w in stack.warnings] == ["var_file_missing"]
    assert "nope.tfvars" in stack.warnings[0].message


def test_var_overrides_and_workspace_reach_every_root(tmp_path: Path) -> None:
    queue_root(tmp_path / "a")
    queue_root(tmp_path / "b")
    stack = parse_stack(tmp_path, ParseOptions(var_overrides={"env": "x"}))
    assert {r.attributes["name"].value for r in stack.resources if r.name == "q"} == {"q-x"}


def test_apply_extraction_records_skips_and_totals(tmp_path: Path) -> None:
    queue_root(tmp_path)
    stack = parse_stack(tmp_path, ParseOptions())
    extraction = ExtractionResult(
        root=tmp_path,
        written=[Path("main.tf")],
        skipped=[
            SkippedEntry(name="run.sh", reason="not_allowed"),
            SkippedEntry(name="link.tf", reason="symlink"),
            SkippedEntry(name="inner.zip", reason="nested_archive"),
        ],
        files_total=4,
    )
    out = apply_extraction(stack, extraction)
    assert out.inventory.files_total == 4
    assert out.inventory.files_skipped == 3
    codes = sorted((w.code, w.message) for w in out.warnings)
    assert codes == [
        ("archive_entry_skipped", "inner.zip: nested archive not extracted"),
        ("archive_entry_skipped", "link.tf: link not extracted"),
    ]


PLAYBOOK = "- hosts: localhost\n  tasks:\n    - debug: msg=hi\n"


class FakeAnsible:
    """Returns one resource and one edge per root, with ``ansible.`` addresses."""

    kind = "ansible"

    def parse_root_with_files(
        self, root_dir: Path, stack_root: Path, options: ParseOptions
    ) -> RootParse:
        rel = root_dir.relative_to(stack_root).as_posix()
        vpc = Resource(
            address="ansible.site.vpc.aws_vpc",
            provider="aws",
            type="aws_vpc",
            name="vpc",
            attributes={},
        )
        subnet = vpc.model_copy(
            update={"address": "ansible.site.subnet.aws_subnet", "type": "aws_subnet"}
        )
        stack = ParsedStack(
            schema_version="1.0",
            tool_version="t",
            stack_kind="ansible",
            created_at=FIXED,
            resources=[vpc, subnet],
            edges=[
                Edge(
                    source=subnet.address,
                    target=vpc.address,
                    kind=EdgeKind.REFERENCE,
                    attribute="vpc_id",
                )
            ],
            unknowns=[],
            inventory=InventoryStats(
                files_total=1, files_parsed=1, files_skipped=0, config_tasks=2
            ),
            warnings=[],
        )
        return RootParse(stack, frozenset({f"{rel}/site.yml"}))


def test_ansible_root_without_parser_is_reported(tmp_path: Path) -> None:
    queue_root(tmp_path / "tf")
    write(tmp_path / "play" / "site.yml", PLAYBOOK)
    stack = StackParser(parse_ansible=False).parse(tmp_path, ParseOptions())
    assert stack.stack_kind == "mixed"
    assert [w.code for w in stack.warnings] == ["ansible_not_parsed"]


def test_mixed_stack_keeps_ansible_prefix(tmp_path: Path) -> None:
    queue_root(tmp_path / "tf")
    write(tmp_path / "play" / "site.yml", PLAYBOOK)
    stack = StackParser(ansible=FakeAnsible()).parse(tmp_path, ParseOptions())
    addresses = {r.address for r in stack.resources}
    assert "ansible.site.vpc.aws_vpc" in addresses and "aws_sqs_queue.q" in addresses
    assert stack.inventory.config_tasks == 2


def test_several_ansible_roots_get_root_after_prefix(tmp_path: Path) -> None:
    write(tmp_path / "a" / "site.yml", PLAYBOOK)
    write(tmp_path / "b" / "site.yml", PLAYBOOK)
    stack = StackParser(ansible=FakeAnsible()).parse(tmp_path, ParseOptions())
    assert stack.stack_kind == "ansible"
    assert [r.address for r in stack.resources] == [
        "ansible.a:site.subnet.aws_subnet",
        "ansible.a:site.vpc.aws_vpc",
        "ansible.b:site.subnet.aws_subnet",
        "ansible.b:site.vpc.aws_vpc",
    ]
    assert {(e.source, e.target) for e in stack.edges} == {
        ("ansible.a:site.subnet.aws_subnet", "ansible.a:site.vpc.aws_vpc"),
        ("ansible.b:site.subnet.aws_subnet", "ansible.b:site.vpc.aws_vpc"),
    }
    assert stack.inventory.files_parsed == 2 and stack.inventory.config_tasks == 4


def test_parse_stack_applies_builtin_data_source_assumptions(tmp_path: Path) -> None:
    write(
        tmp_path / "main.tf",
        'provider "aws" {\n  region = "us-east-2"\n}\n'
        'data "aws_availability_zones" "az" {}\n'
        'resource "aws_subnet" "a" {\n  vpc_id = "vpc-1"\n  cidr_block = "10.0.0.0/24"\n'
        "  availability_zone = data.aws_availability_zones.az.names[0]\n}\n",
    )
    zone = (
        parse_stack(tmp_path, ParseOptions())
        .resource("aws_subnet.a")
        .attributes["availability_zone"]
    )
    assert zone.value == "us-east-2a" and zone.source.value == "assumed"
    plain = StackParser(catalog_assumptions={}).parse(tmp_path, ParseOptions())
    assert plain.resource("aws_subnet.a").attributes["availability_zone"].is_unknown


def test_renaming_reaches_every_place_an_address_is_written() -> None:
    """Placement, ``${...}`` values and reasons name other resources of the root too."""

    def unknown(address: str, value: object = None) -> AttrValue:
        return AttrValue(
            value=value, source=Source.UNKNOWN, reason=f"known after apply: {address}; no value"
        )

    subnet = Resource(
        address="aws_subnet.s", provider="aws", type="aws_subnet", name="s", attributes={}
    )
    server = Resource(
        address="aws_instance.i",
        provider="aws",
        type="aws_instance",
        name="i",
        attributes={
            "subnet_id": unknown("aws_subnet.s", "${aws_subnet.s.id}"),
            "blocks": unknown("aws_subnet.s", [{"id": "x-${aws_subnet.s.id}-${var.n}"}]),
            "ami": AttrValue(value="aws_subnet.s", source=Source.CODE),
        },
        placement=Placement(
            subnet_id=AttrValue(value=["aws_subnet.s", "subnet-1"], source=Source.CODE),
            network_id=unknown("aws_subnet.s"),
        ),
    )
    stack = ParsedStack(
        schema_version="1.0",
        tool_version="t",
        stack_kind="terraform",
        created_at=FIXED,
        resources=[subnet, server],
        edges=[],
        unknowns=[],
        inventory=InventoryStats(files_total=1, files_parsed=1, files_skipped=0),
        warnings=[],
    )
    found = {r.address: r for r in _rename(stack, lambda a: f"root:{a}").resources}
    renamed = found["root:aws_instance.i"]
    values = {k: v.value for k, v in renamed.attributes.items()}
    assert values == {
        "subnet_id": "${root:aws_subnet.s.id}",
        "blocks": [{"id": "x-${root:aws_subnet.s.id}-${var.n}"}],
        "ami": "aws_subnet.s",
    }
    assert (
        renamed.attributes["subnet_id"].reason == "known after apply: root:aws_subnet.s; no value"
    )
    assert renamed.placement.subnet_id.value == ["root:aws_subnet.s", "subnet-1"]
    assert renamed.placement.network_id.reason == "known after apply: root:aws_subnet.s; no value"


@pytest.mark.parametrize(
    "given",
    ['[{"ParameterKey": "Size", "ParameterValue": "70"}]', '["Size=70"]'],
)
def test_a_parameter_list_goes_to_the_templates_and_not_to_terraform(
    tmp_path: Path, given: str
) -> None:
    disk = (
        'resource "aws_ebs_volume" "data" {\n  availability_zone = "eu-west-1a"\n  size = 10\n}\n'
    )
    template = (
        "Parameters:\n  Size: {Type: Number, Default: 5}\nResources:\n  Data:\n"
        "    Type: AWS::EC2::Volume\n"
        "    Properties: {Size: !Ref Size, AvailabilityZone: eu-west-1a}\n"
    )
    for name, text in {"main.tf": disk, "disk.yaml": template, "prod.json": given}.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
    stack = parse_stack(tmp_path, ParseOptions(var_files=[Path("prod.json")]))
    sizes = {r.address: str(r.attributes["size"].value) for r in stack.resources}
    assert sizes == {
        "aws_ebs_volume.data": "10",
        "cloudformation.aws_ebs_volume.Data": "70",
    }
    assert stack.warnings == []


@pytest.mark.parametrize("given", ["[]", "3", '"text"', "null"])
def test_a_variable_file_that_is_no_object_is_named(tmp_path: Path, given: str) -> None:
    (tmp_path / "main.tf").write_text('variable "size" {\n  default = 10\n}\n', encoding="utf-8")
    (tmp_path / "prod.tfvars.json").write_text(given, encoding="utf-8")
    stack = parse_stack(tmp_path, ParseOptions(var_files=[Path("prod.tfvars.json")]))
    assert [w.code for w in stack.warnings] == ["var_file_unreadable"]
