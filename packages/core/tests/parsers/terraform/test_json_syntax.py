"""``.tf.json``: types, provider names and dependencies are bare text; defaults are no templates."""

import json

from stackweight.parsers.base import ParseOptions
from stackweight.parsers.terraform.parser import TerraformParser


def _parse(tmp_path, document, **files):
    (tmp_path / "main.tf.json").write_text(json.dumps(document))
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    return TerraformParser().parse(tmp_path, ParseOptions())


def test_bare_text_is_an_expression(tmp_path):
    stack = _parse(
        tmp_path,
        {
            "provider": {"aws": [{"region": "us-east-1"}, {"alias": "eu", "region": "eu-west-1"}]},
            "variable": {
                "gb": {"type": "number", "default": "30"},
                "names": {"type": "set(string)", "default": ["b", "a", "b"]},
                "disk": {"type": 'object({ kind = optional(string, "gp3") })', "default": {}},
                "text": {"default": "${not.read}"},
            },
            "module": {
                "queue": {
                    "source": "./queue",
                    "providers": {"aws": "aws.eu"},
                    "depends_on": ["aws_vpc.main"],
                }
            },
            "resource": {
                "aws_vpc": {"main": {"cidr_block": "10.0.0.0/16"}},
                "aws_ebs_volume": {
                    "v": {
                        "provider": "aws.eu",
                        "for_each": {"x": {"iops": 3000}, "y": {"iops": 4000}},
                        "size": "${var.gb}",
                        "type": "${var.disk.kind}",
                        "iops": "${each.value.iops}",
                        "depends_on": ["aws_vpc.main"],
                        "tags": {"Text": "${var.text}"},
                        "dynamic": {
                            "part": {
                                "for_each": "${var.names}",
                                "iterator": "it",
                                "content": {"name": "${it.key}"},
                            }
                        },
                    }
                },
            },
        },
        **{"queue/main.tf": 'resource "aws_sqs_queue" "q" {}'},
    )
    found = {r.address: r for r in stack.resources}
    x = found['aws_ebs_volume.v["x"]']
    assert {k: v.value for k, v in x.attributes.items()} == {
        "size": 30,
        "type": "gp3",
        "iops": 3000,
        "tags": {"Text": "${not.read}"},
        "part": [{"name": "a"}, {"name": "b"}],
    }
    assert found['aws_ebs_volume.v["y"]'].attributes["iops"].value == 4000
    assert x.placement.region.value == "eu-west-1"
    assert found["module.queue.aws_sqs_queue.q"].placement.region.value == "eu-west-1"
    assert (x.address, "aws_vpc.main") in {(e.source, e.target) for e in stack.edges}
    assert stack.unknowns == []


def test_a_value_file_in_json_holds_no_templates(tmp_path):
    stack = _parse(
        tmp_path,
        {
            "provider": {"aws": {"region": "eu-west-1"}},
            "variable": {"text": {"type": "string"}},
            "resource": {"aws_sqs_queue": {"q": {"name": "${var.text}"}}},
        },
        **{"terraform.tfvars.json": json.dumps({"//": "note", "text": "a%{b}${c}"})},
    )
    assert stack.resources[0].attributes["name"].value == "a%{b}${c}"
