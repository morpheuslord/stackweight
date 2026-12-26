"""Nothing read from a stack holds a character that a file or a database refuses."""

import json
from pathlib import Path

import pytest

from stackweight.characters import character, load_json, storable
from stackweight.models.parsed_stack import ParsedStack
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack

BAD = "\ufffd"
SMILE = "\U0001f600"

HCL = """resource "aws_instance" "a" {
  instance_type = "t3.micro"
  ami           = "x%s"
}
"""
TF_JSON = '{"resource": {"aws_instance": {"a": {"instance_type": "t3.micro", "ami": "x%s"}}}}'
TEMPLATE = '{"Resources": {"A": {"Type": "AWS::EC2::Instance", "Properties": {"ImageId": "x%s"}}}}'
ARM = """{
  "$schema": "https://schema.management.azure.com/schemas/2019-04-01/deploymentTemplate.json#",
  "contentVersion": "1.0.0.0",
  "resources": [{"type": "Microsoft.Storage/storageAccounts", "apiVersion": "2023-01-01",
    "name": "x%s", "location": "eastus", "sku": {"name": "Standard_LRS"}, "kind": "StorageV2"}]
}"""
PLAYBOOK = """- hosts: localhost
  tasks:
    - name: a
      amazon.aws.ec2_instance:
        name: a
        image_id: %s
        instance_type: t3.micro
        region: us-east-1
"""


def parsed(root: Path, name: str, text: str) -> ParsedStack:
    (root / name).write_text(text, encoding="utf-8")
    return parse_stack(root, ParseOptions())


def test_a_number_without_a_character_gives_the_replacement() -> None:
    assert [character(c) for c in (0, 0xD800, 0xDFFF, 0x110000, -1)] == [BAD] * 5
    assert [character(c) for c in (1, 0xD7FF, 0xE000, 0x10FFFF)] == list(
        "\x01\ud7ff\ue000\U0010ffff"
    )


def test_halves_are_joined_wherever_they_are() -> None:
    data = {"\ud83d\ude00": ["\ud83d", 1, None, {"a": "b\0c"}]}
    assert storable(data) == {SMILE: [BAD, 1, None, {"a": f"b{BAD}c"}]}
    assert load_json(r'["\ud83d\ude00", "\ud83d", "\u0000", "\\ud83d"]') == [
        SMILE, BAD, BAD, r"\ud83d",
    ]  # fmt: skip


@pytest.mark.parametrize(
    ("name", "text", "escape", "read"),
    [
        ("main.tf", HCL, r"\U00110000", BAD),
        ("main.tf", HCL, r"\uD800", BAD),
        ("main.tf", HCL, r"\u0000", BAD),
        ("main.tf", HCL, r"\u00e9", "\u00e9"),
        ("main.tf", HCL, r"\uD8+0", r"\uD8+0"),
        ("main.tf.json", TF_JSON, r"\uD800", BAD),
        ("main.tf.json", TF_JSON, r"\uD83D\uDE00", SMILE),
        ("template.json", TEMPLATE, r"\uD800", BAD),
        ("template.json", TEMPLATE, r"\u0000", BAD),
        ("azuredeploy.json", ARM, r"\uD800", BAD),
        ("azuredeploy.json", ARM, r"\uD83D\uDE00", SMILE),
    ],
)
def test_every_format_gives_text_that_can_be_stored(
    tmp_path: Path, name: str, text: str, escape: str, read: str
) -> None:
    stack = parsed(tmp_path, name, text % escape)
    assert len(stack.resources) == 1
    assert f"x{read}" in json.dumps(
        json.loads(stack.model_dump_json()), ensure_ascii=False
    ).replace("\\\\", "\\")


@pytest.mark.parametrize("value", [r'"\U00110000"', r'"\uD800"', "2026-13-45"])
def test_a_playbook_that_cannot_be_read_says_why(tmp_path: Path, value: str) -> None:
    stack = parsed(tmp_path, "site.yml", PLAYBOOK % value)
    assert stack.resources == []
    assert [w.code for w in stack.warnings] == ["ansible_yaml_error"]
    assert "at line 6" in stack.warnings[0].message
