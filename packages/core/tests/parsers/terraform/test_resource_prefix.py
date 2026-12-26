"""``resource.aws_vpc.main`` is another way to write ``aws_vpc.main``."""

from stackweight.parsers.base import ParseOptions
from stackweight.parsers.terraform.parser import TerraformParser


def test_the_prefix(tmp_path):
    (tmp_path / "main.tf").write_text(
        """
        provider "aws" { region = "eu-west-1" }
        resource "aws_vpc" "main" {
          count      = 2
          cidr_block = "10.${count.index}.0.0/16"
        }
        resource "aws_subnet" "s" {
          vpc_id     = resource.aws_vpc.main[1].id
          cidr_block = resource.aws_vpc.main[1].cidr_block
          tags       = { Names = join(",", [for resource in [{ name = "a" }] : resource.name]) }
        }
        """
    )
    stack = TerraformParser().parse(tmp_path, ParseOptions())
    subnet = next(r for r in stack.resources if r.type == "aws_subnet")
    assert subnet.attributes["cidr_block"].value == "10.1.0.0/16"
    assert subnet.attributes["tags"].value == {"Names": "a"}
    assert {(e.source, e.target) for e in stack.edges} == {("aws_subnet.s", "aws_vpc.main[1]")}
