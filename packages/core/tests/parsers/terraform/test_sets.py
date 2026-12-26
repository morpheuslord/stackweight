"""Sets are not lists: their elements have no index, and a loop's key is the element."""

import pytest

from stackweight.models.values import Unknown
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.terraform.parser import TerraformParser
from stackweight.parsers.terraform.scope import Scope


@pytest.mark.parametrize(
    ("expr", "value"),
    [
        ('{ for k, v in toset(["b", "a"]) : k => v }', {"a": "a", "b": "b"}),
        ('[for k, v in setunion(["b"], ["a"]) : k]', ["a", "b"]),
        ('[for k, v in setproduct(toset(["b"]), toset(["a"])) : k]', [["b", "a"]]),
        ('[for k, v in setproduct(["b"], ["a"]) : k]', [0]),
        ('[for k, v in tolist(toset(["b", "a"])) : k]', [0, 1]),
        ('tolist(toset(["b", "a"]))[0]', "a"),
        ('toset(["a"]) == ["a"]', False),
        ('toset(["a"]) == toset(["a", "a"])', True),
        ('type(toset(["a"]))', "set"),
        ('try(toset(["a"])[0], "no index")', "no index"),
    ],
)
def test_set_values(ev, expr, value):
    assert ev.evaluate(expr, Scope()) == value


def test_a_set_has_no_index(ev):
    out = ev.evaluate('toset(["a"])[0]', Scope())
    assert out == Unknown.of("the elements of a set have no index")


def test_blocks_made_from_a_variable_that_is_a_set(tmp_path):
    (tmp_path / "main.tf").write_text(
        """
        provider "aws" { region = "eu-west-1" }
        variable "devices" {
          type    = set(string)
          default = ["/dev/sdg", "/dev/sdf"]
        }
        variable "pin" {
          type      = number
          default   = 123456789
          sensitive = true
        }
        resource "aws_instance" "s" {
          cpu_core_count = var.pin
          dynamic "ebs_block_device" {
            for_each = var.devices
            content { device_name = ebs_block_device.key }
          }
        }
        """
    )
    [server] = TerraformParser().parse(tmp_path, ParseOptions()).resources
    assert server.attributes["ebs_block_device"].value == [
        {"device_name": "/dev/sdf"},
        {"device_name": "/dev/sdg"},
    ]
    assert server.attributes["cpu_core_count"].value == "***"
