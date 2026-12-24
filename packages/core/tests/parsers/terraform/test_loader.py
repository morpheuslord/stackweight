import json
from pathlib import Path

from stackweight.parsers.terraform.loader import (
    BLOCK_MARKER,
    LABELS_KEY,
    BlockKind,
    load_module,
    load_tfvars,
    unwrap_expression,
)


def _write(root: Path, name: str, text: str) -> None:
    (root / name).parent.mkdir(parents=True, exist_ok=True)
    (root / name).write_text(text, encoding="utf-8")


def _block(mod, kind, *labels):
    return next(b for b in mod.blocks if b.kind is kind and b.labels == labels)


def test_loads_tf_and_tf_json(tmp_path):
    _write(tmp_path, "main.tf", 'resource "aws_vpc" "main" {\n  cidr_block = "10.0.0.0/16"\n}\n')
    _write(
        tmp_path,
        "extra.tf.json",
        json.dumps({"resource": {"aws_subnet": {"a": {"vpc_id": "${aws_vpc.main.id}"}}}}),
    )
    mod = load_module(tmp_path, tmp_path)
    assert _block(mod, BlockKind.RESOURCE, "aws_vpc", "main").body == {
        "cidr_block": '"10.0.0.0/16"'
    }
    assert _block(mod, BlockKind.RESOURCE, "aws_subnet", "a").body == {
        "vpc_id": '"${aws_vpc.main.id}"'
    }
    assert mod.files == ["extra.tf.json", "main.tf"]


def test_records_file_and_line_origin(tmp_path):
    _write(tmp_path, "app/net.tf", '\n\nvariable "env" {\n  default = "dev"\n}\n')
    mod = load_module(tmp_path / "app", tmp_path)
    block = _block(mod, BlockKind.VARIABLE, "env")
    assert block.origin.file == "app/net.tf"
    assert block.origin.line == 3


def test_expressions_are_unwrapped(tmp_path):
    _write(
        tmp_path,
        "main.tf",
        'locals {\n  a = var.x + 1\n  b = "lit"\n  c = { (var.k) = 1, "x-y" = 2, z = 3 }\n'
        "  d = <<-EOT\n    hi ${var.x}\n  EOT\n}\n",
    )
    body = _block(load_module(tmp_path, tmp_path), BlockKind.LOCALS).body
    assert body["a"] == "var.x + 1"
    assert body["b"] == '"lit"'
    assert body["c"] == {"${(var.k)}": 1, "x-y": 2, "z": 3}
    assert body["d"] == '"hi ${var.x}\\n"'


def test_nested_blocks_marked(tmp_path):
    _write(
        tmp_path,
        "main.tf",
        'resource "aws_instance" "a" {\n  ebs_block_device {\n    volume_size = 10\n  }\n'
        '  dynamic "ingress" {\n    for_each = var.rules\n'
        "    content {\n      port = 1\n    }\n  }\n}\n",
    )
    body = _block(load_module(tmp_path, tmp_path), BlockKind.RESOURCE, "aws_instance", "a").body
    assert body["ebs_block_device"] == [{BLOCK_MARKER: True, "volume_size": 10}]
    dyn = body["dynamic"][0]
    assert dyn[LABELS_KEY] == ["ingress"]
    assert dyn["for_each"] == "var.rules"
    assert dyn["content"] == [{BLOCK_MARKER: True, "port": 1}]


def test_override_file_replaces_attribute(tmp_path):
    _write(
        tmp_path,
        "main.tf",
        'resource "aws_instance" "a" {\n  instance_type = "t3.micro"\n  ami = "ami-1"\n'
        "  ebs_block_device {\n    volume_size = 10\n  }\n  ebs_block_device {\n"
        '    volume_size = 20\n  }\n}\nlocals {\n  env = "dev"\n}\n',
    )
    _write(
        tmp_path,
        "main_override.tf",
        'resource "aws_instance" "a" {\n  instance_type = "m5.large"\n'
        '  ebs_block_device {\n    volume_size = 99\n  }\n}\nlocals {\n  env = "prod"\n}\n',
    )
    mod = load_module(tmp_path, tmp_path)
    body = _block(mod, BlockKind.RESOURCE, "aws_instance", "a").body
    assert body["instance_type"] == '"m5.large"'
    assert body["ami"] == '"ami-1"'
    assert body["ebs_block_device"] == [{BLOCK_MARKER: True, "volume_size": 99}]
    assert _block(mod, BlockKind.LOCALS).body["env"] == '"prod"'
    assert len([b for b in mod.blocks if b.kind is BlockKind.RESOURCE]) == 1


def test_override_without_target_warns(tmp_path):
    _write(tmp_path, "main.tf", 'variable "a" {}\n')
    _write(tmp_path, "override.tf", 'variable "b" {\n  default = 1\n}\n')
    mod = load_module(tmp_path, tmp_path)
    assert [w.code for w in mod.warnings] == ["override_unmatched"]


def test_syntax_error_becomes_warning_not_crash(tmp_path):
    _write(tmp_path, "broken.tf", 'resource "a" "b" {\n  x = \n}\n')
    _write(tmp_path, "ok.tf", 'variable "env" {}\n')
    mod = load_module(tmp_path, tmp_path)
    assert [w.code for w in mod.warnings] == ["hcl_syntax"]
    assert mod.warnings[0].origin.file == "broken.tf"
    assert mod.warnings[0].origin.line == 2
    assert [b.labels for b in mod.blocks] == [("env",)]
    assert mod.skipped == ["broken.tf"]


def test_a_block_named_like_an_attribute_becomes_a_warning(tmp_path):
    """Found by fuzzing: hcl2 raises a bare RuntimeError for it."""
    _write(tmp_path, "twice.tf", "a = 1\na {\n}\n")
    mod = load_module(tmp_path, tmp_path)
    assert [w.code for w in mod.warnings] == ["hcl_syntax"]
    assert "already defined" in mod.warnings[0].message


def test_invalid_json_becomes_warning(tmp_path):
    _write(tmp_path, "bad.tf.json", "{nope")
    mod = load_module(tmp_path, tmp_path)
    assert [w.code for w in mod.warnings] == ["hcl_syntax"]


def test_undecodable_file_becomes_warning(tmp_path):
    (tmp_path / "bin.tf").write_bytes(b"\xff\xfe\x00bad")
    mod = load_module(tmp_path, tmp_path)
    assert [w.code for w in mod.warnings] == ["unreadable_file"]


def test_json_blocks_and_comments(tmp_path):
    doc = {
        "//": "comment",
        "variable": {"env": {"default": "dev"}},
        "locals": {"x": "${var.env}-a"},
        "provider": {"aws": [{"region": "eu-west-1"}, {"alias": "us", "region": "us-east-1"}]},
        "resource": {
            "aws_instance": {
                "api": {
                    "count": 2,
                    "tags": {"Name": "api"},
                    "root_block_device": {"volume_size": 30},
                    "dynamic": {"ebs": {"for_each": "${var.v}", "content": {"size": 1}}},
                }
            }
        },
        "module": {"app": {"source": "./app", "inputs": {"a": 1}}},
    }
    _write(tmp_path, "main.tf.json", json.dumps(doc))
    mod = load_module(tmp_path, tmp_path)
    assert _block(mod, BlockKind.VARIABLE, "env").body == {"default": '"dev"'}
    assert _block(mod, BlockKind.LOCALS).body == {"x": '"${var.env}-a"'}
    assert len([b for b in mod.blocks if b.kind is BlockKind.PROVIDER]) == 2
    body = _block(mod, BlockKind.RESOURCE, "aws_instance", "api").body
    assert body["tags"] == {"Name": '"api"'}
    assert body["root_block_device"] == [{BLOCK_MARKER: True, "volume_size": 30}]
    assert body["dynamic"][0][LABELS_KEY] == ["ebs"]
    assert body["dynamic"][0]["content"] == [{BLOCK_MARKER: True, "size": 1}]
    assert _block(mod, BlockKind.MODULE, "app").body["inputs"] == {"a": 1}


def test_other_block_types_ignored(tmp_path):
    text = 'moved {\n  from = a.b\n  to = a.c\n}\noutput "o" {\n  value = 1\n}\n'
    _write(tmp_path, "main.tf", text)
    mod = load_module(tmp_path, tmp_path)
    assert [(b.kind, b.labels) for b in mod.blocks] == [(BlockKind.OUTPUT, ("o",))]


def test_load_tfvars(tmp_path):
    _write(tmp_path, "terraform.tfvars", 'env = "prod"\nn = 3\n')
    _write(tmp_path, "x.tfvars.json", json.dumps({"env": "stage", "m": {"a": 1}}))
    assert load_tfvars(tmp_path / "terraform.tfvars") == {"env": '"prod"', "n": 3}
    assert load_tfvars(tmp_path / "x.tfvars.json") == {"env": '"stage"', "m": {"a": 1}}


def test_unwrap_expression():
    assert unwrap_expression("${a.b}") == "a.b"
    assert unwrap_expression('"x"') == '"x"'
    assert unwrap_expression("string") == "string"
