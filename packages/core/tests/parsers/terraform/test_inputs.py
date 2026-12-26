"""Values of variables that need Terraform's own rules: null, types in short, text for a count."""

from stackweight.parsers.base import ParseOptions
from stackweight.parsers.terraform.parser import TerraformParser

AWS = 'provider "aws" { region = "eu-west-1" }\n'


def _parse(tmp_path, files, **options):
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    stack = TerraformParser().parse(tmp_path, ParseOptions(**options))
    return {r.address: {k: v.value for k, v in r.attributes.items()} for r in stack.resources}


def test_null_gives_the_default_when_the_variable_is_not_nullable(tmp_path):
    variables = """
        variable "a" {
          default  = 7
          nullable = false
        }
        variable "b" { default = 8 }
        variable "c" {
          default  = 9
          nullable = false
        }
        variable "d" {
          type     = number
          nullable = false
        }
        resource "aws_ebs_volume" "v" {
          size       = var.a
          iops       = var.b
          throughput = var.c
          final      = var.d
        }
    """
    found = _parse(
        tmp_path,
        {
            "main.tf": AWS
            + variables
            + 'module "m" {\n  source = "./m"\n  a = null\n  b = null\n  c = 5\n  d = null\n}\n',
            "m/main.tf": variables,
            "terraform.tfvars": "a = 3\nb = null\nc = null\nd = null\n",
            "z.auto.tfvars": "a = null\n",
        },
        var_overrides={"c": None},
    )
    root = {"size": 7, "iops": None, "throughput": 9, "final": None}
    assert found["aws_ebs_volume.v"] == root
    child = {"size": 7, "iops": None, "throughput": 5, "final": None}
    assert found["module.m.aws_ebs_volume.v"] == child


def test_types_in_short_and_null_for_a_required_attribute(tmp_path):
    found = _parse(
        tmp_path,
        {
            "main.tf": AWS
            + """
            variable "sizes" {
              type    = list
              default = [5, 6]
            }
            variable "kinds" {
              type    = map
              default = { a = "gp3" }
            }
            variable "disk" {
              type    = object({ size = number, iops = number })
              default = { size = 9, iops = null }
            }
            resource "aws_ebs_volume" "v" {
              size = var.sizes[1]
              type = var.kinds["a"]
            }
            resource "aws_ebs_volume" "w" {
              size = var.disk.size
              iops = var.disk.iops
            }
            """
        },
    )
    assert found["aws_ebs_volume.v"] == {"size": 6, "type": "gp3"}
    assert found["aws_ebs_volume.w"] == {"size": 9, "iops": None}


def test_a_count_written_as_text(tmp_path):
    text = 'variable "n" { default = "2" }\nresource "aws_sqs_queue" "q" { count = var.n }\n'
    assert sorted(_parse(tmp_path, {"main.tf": AWS + text})) == [
        "aws_sqs_queue.q[0]",
        "aws_sqs_queue.q[1]",
    ]
