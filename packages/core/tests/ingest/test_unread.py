"""Files that no finder recognises are named, and count as left out."""

from __future__ import annotations

import time
from collections.abc import Mapping
from pathlib import Path

import pytest

from stackweight.models.left_out import left_out
from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.errors import StackNotFound
from stackweight.parsers.registry import parse_stack

QUEUE = 'resource "aws_sqs_queue" "q" {\n  name = "q"\n}\n'
MANIFEST = "apiVersion: v1\nkind: Service\nmetadata: {name: café}\nspec: {type: LoadBalancer}\n"
TEMPLATE = (
    '{"Resources": {"Disk": {"Type": "AWS::EC2::Volume", "Properties": '
    '{"Size": 50, "AvailabilityZone": "eu-west-1a", "Tags": [{"Key": "é", "Value": "x"}]}}}}'
)


def parse(root: Path, files: Mapping[str, str | bytes]) -> ParsedStack:
    for name, content in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode())
    return parse_stack(root, ParseOptions())


@pytest.mark.parametrize(
    ("name", "content", "why"),
    [
        ("k8s/web.yaml", MANIFEST.encode("latin-1"), "it is not UTF-8 text"),
        ("k8s/web.yaml", MANIFEST.encode("utf-16-le"), "it is saved as UTF-16"),
        ("disk.json", TEMPLATE.encode("latin-1"), "it is not UTF-8 text"),
        ("disk.json", TEMPLATE.encode("utf-16-le"), "it is saved as UTF-16"),
        ("main.bicep", "param é string".encode("latin-1"), "it is not UTF-8 text"),
    ],
)
def test_a_file_that_is_not_utf8_is_named(
    tmp_path: Path, name: str, content: bytes, why: str
) -> None:
    stack = parse(tmp_path / "a", {"main.tf": QUEUE, name: content})
    (missing,) = left_out(stack.warnings)
    assert missing.file == name
    assert why in missing.reason
    with pytest.raises(StackNotFound, match=f"{name} was not read: {why}"):
        parse(tmp_path / "b", {name: content})


def test_a_manifest_that_powershell_saved_is_read(tmp_path: Path) -> None:
    """Its files are UTF-16 with a mark, which the tools of Kubernetes and Azure read."""
    stack = parse(tmp_path, {"web.yaml": MANIFEST.encode("utf-16")})
    assert any(r.type == "kubernetes_service" for r in stack.resources)


def test_a_template_over_the_limit_is_named(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for module in ("tree", "unread"):
        monkeypatch.setattr(f"stackweight.ingest.{module}.MAX_TEMPLATE_BYTES", 100)
    other = '{"rows": [' + "1, " * 100 + "1]}"
    stack = parse(tmp_path, {"main.tf": QUEUE, "disk.json": TEMPLATE, "data.json": other})
    assert [m.file for m in left_out(stack.warnings)] == ["disk.json"]


def test_a_link_is_named_where_a_file_is_missing(tmp_path: Path) -> None:
    outside = tmp_path / "outside.yaml"
    outside.write_text(MANIFEST)
    (tmp_path / "stack" / "k8s").mkdir(parents=True)
    (tmp_path / "stack" / "k8s" / "web.yaml").symlink_to(outside)
    stack = parse(tmp_path / "stack", {"main.tf": QUEUE})
    (missing,) = left_out(stack.warnings)
    assert missing.what == "k8s/web.yaml"
    assert "is a link out of the stack" in missing.reason


def test_files_that_are_not_code_are_not_named(tmp_path: Path) -> None:
    files = {
        "main.tf": QUEUE,
        "data/names.json": '["é"]'.encode("latin-1"),
        "node_modules/x/broken.yaml": b"\xff\xfe\x00",
        "logo.png": b"\x89PNG\x00\xff",
    }
    assert parse(tmp_path, files).warnings == []


@pytest.mark.parametrize(
    "text",
    [
        TEMPLATE.replace('"Type"', 'Type"').replace('"Size"', "Size"),
        "<<<<<<< HEAD\n" + TEMPLATE + "\n=======\n>>>>>>> prices\n",
        TEMPLATE[:-3],
    ],
)
def test_a_broken_template_on_one_line_is_still_a_template(tmp_path: Path, text: str) -> None:
    stack = parse(tmp_path, {"main.tf": QUEUE, "disk.json": text})
    assert "disk.json" in {m.file for m in left_out(stack.warnings)}


@pytest.mark.parametrize(
    ("name", "text", "looks_like"),
    [
        ("web.yaml", MANIFEST.replace("kind:", "kind"), "Kubernetes objects"),
        ("web.yaml", MANIFEST.replace("apiVersion:", "apiVersion"), "Kubernetes objects"),
        ("site.yml", "- hosts localhost\n  tasks: []\n", "an Ansible playbook"),
        ("site.yml", "[{hosts: a, tasks: [{debug: '{{ a }}'\n", "an Ansible playbook"),
        (
            "disk.yaml",
            "Resources\n  A:\n    Type: AWS::EC2::Volume\n    Properties: {Size: 9}\n",
            "a CloudFormation template",
        ),
    ],
)
def test_code_too_broken_to_be_recognised_is_named(
    tmp_path: Path, name: str, text: str, looks_like: str
) -> None:
    (missing,) = left_out(parse(tmp_path, {"main.tf": QUEUE, name: text}).warnings)
    assert missing.file == name
    assert f"it looks like {looks_like} and has an error" in missing.reason


def test_a_template_of_another_tool_is_not_broken(tmp_path: Path) -> None:
    templated = MANIFEST.replace("kind:", "kind") + "{% if a %}\n{{ b }}: {\n"
    files = {"main.tf": QUEUE, "web.yaml": templated, "note.yaml": "a: [\n"}
    assert parse(tmp_path, files).warnings == []


def test_a_linked_terraform_file_is_read_as_terraform_does(tmp_path: Path) -> None:
    """Its modules are called from there, so their folders are no roots of their own."""
    shared = tmp_path / "shared.tf"
    shared.write_text('module "m" {\n  source = "./m"\n  n = "mail"\n}\n')
    module = 'variable "n" {}\nresource "aws_sqs_queue" "q" {\n  name = var.n\n}\n'
    (tmp_path / "stack" / "m").mkdir(parents=True)
    (tmp_path / "stack" / "shared.tf").symlink_to(shared)
    stack = parse(tmp_path / "stack", {"m/main.tf": module, "main.tf": QUEUE})
    assert [r.address for r in stack.resources] == ["aws_sqs_queue.q", "module.m.aws_sqs_queue.q"]
    assert stack.warnings == []


@pytest.mark.parametrize(
    "text",
    ["hosts ", "\n", "- \n", "{", '"Type" : ', "Resources", "apiVersion\n", "<<<<<<<", "a: ["],
)
def test_looking_at_a_file_takes_time_in_line_with_its_size(tmp_path: Path, text: str) -> None:
    files = {f"{n}.{end}": text * 200_000 for n, end in enumerate(("yaml", "json", "template"))}
    started = time.process_time()
    parse(tmp_path, {"main.tf": QUEUE, **files})
    assert time.process_time() - started < 20
