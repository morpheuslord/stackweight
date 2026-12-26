"""Regions of the providers a module gets under a name of its own, and of ``for_each``."""

from stackweight.parsers.base import ParseOptions
from stackweight.parsers.terraform.parser import TerraformParser

QUEUE = 'resource "aws_sqs_queue" "q" {}\n'


def _regions(tmp_path, files):
    for name, text in files.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text)
    stack = TerraformParser().parse(tmp_path, ParseOptions())
    return {r.address: r.placement.region.value for r in stack.resources}


def test_an_alias_the_module_declares(tmp_path):
    found = _regions(
        tmp_path,
        {
            "main.tf": """
            provider "aws" { region = "us-east-1" }
            provider "aws" {
              alias  = "eu"
              region = "eu-west-1"
            }
            module "copy" {
              source    = "./copy"
              providers = { aws = aws, aws.target = aws.eu }
            }
            """,
            "copy/main.tf": QUEUE
            + """
            resource "aws_sqs_queue" "target" { provider = aws.target }
            module "deep" {
              source    = "../deep"
              providers = { aws = aws.target }
            }
            """,
            "deep/main.tf": QUEUE,
        },
    )
    assert found == {
        "module.copy.aws_sqs_queue.q": "us-east-1",
        "module.copy.aws_sqs_queue.target": "eu-west-1",
        "module.copy.module.deep.aws_sqs_queue.q": "eu-west-1",
    }


def test_a_provider_for_each_region(tmp_path):
    found = _regions(
        tmp_path,
        {
            "main.tf": """
            variable "regions" { default = ["eu-west-1", "ap-south-1"] }
            data "http" "x" {}
            provider "aws" { region = "us-east-1" }
            provider "aws" {
              alias    = "by"
              for_each = toset(var.regions)
              region   = each.value
            }
            provider "aws" {
              alias    = "unknown"
              for_each = toset(jsondecode(data.http.x.response_body))
              region   = each.value
            }
            provider "aws" {
              alias    = "wrong"
              for_each = 5
              region   = each.value
            }
            resource "aws_sqs_queue" "q" {
              for_each = toset(var.regions)
              provider = aws.by[each.key]
            }
            resource "aws_sqs_queue" "none" { provider = aws.unknown["eu-west-1"] }
            resource "aws_sqs_queue" "late" { provider = aws.by[data.http.x.id] }
            resource "aws_sqs_queue" "bad" { provider = aws.wrong["a"] }
            module "m" {
              source    = "./m"
              for_each  = toset(var.regions)
              providers = { aws = aws.by[each.key] }
            }
            """,
            "m/main.tf": QUEUE,
        },
    )
    assert found == {
        'aws_sqs_queue.q["eu-west-1"]': "eu-west-1",
        'aws_sqs_queue.q["ap-south-1"]': "ap-south-1",
        "aws_sqs_queue.none": None,
        "aws_sqs_queue.late": None,
        "aws_sqs_queue.bad": None,
        'module.m["eu-west-1"].aws_sqs_queue.q': "eu-west-1",
        'module.m["ap-south-1"].aws_sqs_queue.q': "ap-south-1",
    }
