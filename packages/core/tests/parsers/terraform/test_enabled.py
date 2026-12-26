"""OpenTofu's ``enabled`` in ``lifecycle``: a block that is there or not, without ``count``."""

from stackweight.parsers.base import ParseOptions
from stackweight.parsers.terraform.parser import TerraformParser


def test_enabled(tmp_path):
    (tmp_path / "m").mkdir()
    (tmp_path / "m/main.tf").write_text('resource "aws_sqs_queue" "q" {}\n')
    (tmp_path / "main.tf").write_text(
        """
        provider "aws" { region = "eu-west-1" }
        variable "on" { default = false }
        variable "late" {}
        resource "aws_eip" "off" {
          lifecycle { enabled = var.on }
        }
        resource "aws_eip" "on" {
          lifecycle { enabled = !var.on }
        }
        resource "aws_eip" "late" {
          lifecycle { enabled = var.late }
        }
        resource "aws_eip" "plain" {
          tags = { Off = aws_eip.off == null ? "none" : "one" }
          lifecycle { prevent_destroy = true }
        }
        module "off" {
          source = "./m"
          lifecycle { enabled = var.on }
        }
        """
    )
    stack = TerraformParser().parse(tmp_path, ParseOptions())
    found = {r.address: r for r in stack.resources}
    assert sorted(found) == ["aws_eip.late[*]", "aws_eip.on", "aws_eip.plain"]
    assert found["aws_eip.plain"].attributes["tags"].value == {"Off": "none"}
    assert {(u.address, u.attribute) for u in stack.unknowns if u.address} == {
        ("aws_eip.late[*]", "lifecycle.enabled")
    }
