"""A file with values goes to the readers that it is for, and a broken one is told once."""

from __future__ import annotations

from pathlib import Path

import pytest

from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack

CODE = {
    "terraform": ("main.tf", 'variable "size" {\n  default = "none"\n}\n'
                  'resource "aws_ebs_volume" "disk" {\n  type = var.size\n}\n'),
    "cloudformation": (
        "disk.yaml",
        "Parameters:\n  size: {Type: String, Default: none}\nResources:\n  Disk:\n"
        "    Type: AWS::EC2::Volume\n    Properties: {VolumeType: !Ref size}\n",
    ),
    "arm": (
        "azuredeploy.json",
        '{"$schema": "https://schema.management.azure.com/schemas/2019-04-01/'
        'deploymentTemplate.json#", "contentVersion": "1.0.0.0",'
        ' "parameters": {"size": {"type": "string", "defaultValue": "none"}}, "resources": []}',
    ),
    "kubernetes": ("chart/Chart.yaml", "apiVersion: v2\nname: shop\nversion: 1.0.0\n"),
}  # fmt: skip


def told(folder: Path, name: str, content: bytes | str, *frameworks: str) -> list[str]:
    """Return the warnings about a file with values beside code of these frameworks."""
    for framework in frameworks:
        file, code = CODE[framework]
        (folder / file).parent.mkdir(exist_ok=True)
        (folder / file).write_text(code, encoding="utf-8")
    without = parse_stack(folder, ParseOptions()).warnings
    given = folder.parent / f"given-{folder.name}" / name  # not a part of the stack itself
    given.parent.mkdir()
    given.write_bytes(content if isinstance(content, bytes) else content.encode())
    options = ParseOptions(var_files=[given])
    stack = parse_stack(folder, options, allow_external_var_files=True)
    return [w.message for w in stack.warnings if w not in without]


@pytest.mark.parametrize(
    ("name", "content"),
    [
        ("v.json", '[{"ParameterKey": "size", "ParameterValue": "gp3"}]'),
        ("v.json", '["size=gp3"]'),
        ("v.json", '{"Parameters": {"size": "gp3"}}'),
        ("v.json", '{"parameters": {"size": {"value": "gp3"}}}'),
        ("v.json", '{"size": "gp3"}'),
        ("v.yaml", "size: gp3\n"),
        ("v.yaml", "- size=gp3\n"),
        ("v.yaml", "image: {tag: 1}\n"),
        ("v.tfvars", 'size = "gp3"\n'),
        ("v.bicepparam", "param size = 'gp3'\n"),
        ("values", 'size = "gp3"\n'),
        ("values", "size: gp3\n"),
    ],
)
def test_nobody_complains_about_a_file_for_another(tmp_path: Path, name: str, content: str) -> None:
    assert told(tmp_path, name, content, *CODE) == []


@pytest.mark.parametrize(
    "content", [b"3", b"[1, 2]", b'{"size": ', b"caf\xe9", b"[" * 50_000, b'"text"']
)
@pytest.mark.parametrize("name", ["v.json", "v.yaml", "v.tfvars.json"])
@pytest.mark.parametrize("frameworks", [("terraform",), ("arm",), tuple(CODE)])
def test_a_file_that_nobody_can_read_is_told_once(
    tmp_path: Path, name: str, content: bytes, frameworks: tuple[str, ...]
) -> None:
    messages = told(tmp_path, name, content, *frameworks)
    assert len(messages) == 1
    assert name in messages[0]


def test_the_message_says_what_was_expected(tmp_path: Path) -> None:
    assert told(tmp_path, "v.json", "[]", "terraform") == [
        "none of the values in variable file v.json is used: "
        "expected an object with a value for each variable"
    ]


def test_a_file_for_code_that_is_not_there(tmp_path: Path) -> None:
    assert told(tmp_path, "v.tfvars", "size = 1\n", "cloudformation") == [
        "variable file v.tfvars is not used: it is for Terraform, and none is here"
    ]


def test_objects_in_each_other_without_end(tmp_path: Path) -> None:
    deep = '{"size": ' * 3_000 + "1" + "}" * 3_000
    assert told(tmp_path, "v.json", deep, "terraform") is not None
