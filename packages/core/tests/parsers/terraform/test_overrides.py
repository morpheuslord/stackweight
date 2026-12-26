"""Override files replace blocks by type, whether written out or made by ``dynamic``."""

from stackweight.parsers.base import ParseOptions
from stackweight.parsers.terraform.parser import TerraformParser


def test_blocks_of_a_type_are_replaced_however_they_are_made(tmp_path):
    (tmp_path / "main.tf").write_text(
        """
        provider "aws" { region = "eu-west-1" }
        resource "aws_instance" "a" {
          dynamic "ebs_block_device" {
            for_each = [1, 2]
            content { volume_size = 10 }
          }
          dynamic "ephemeral_block_device" {
            for_each = [1]
            content { device_name = "e" }
          }
        }
        resource "aws_instance" "b" {
          ebs_block_device { volume_size = 10 }
          root_block_device { volume_size = 11 }
        }
        resource "aws_instance" "c" {
          dynamic "ebs_block_device" {
            for_each = [1, 2]
            content { volume_size = 10 }
          }
        }
        """
    )
    (tmp_path / "x_override.tf").write_text(
        """
        resource "aws_instance" "a" {
          ebs_block_device { volume_size = 99 }
        }
        resource "aws_instance" "b" {
          dynamic "ebs_block_device" {
            for_each = [1, 2]
            content { volume_size = 77 }
          }
        }
        resource "aws_instance" "c" {
          dynamic "ebs_block_device" {
            for_each = [1]
            content { volume_size = 55 }
          }
        }
        """
    )
    stack = TerraformParser().parse(tmp_path, ParseOptions())
    assert [{k: v.value for k, v in r.attributes.items()} for r in stack.resources] == [
        {
            "ebs_block_device": [{"volume_size": 99}],
            "ephemeral_block_device": [{"device_name": "e"}],
        },
        {
            "ebs_block_device": [{"volume_size": 77}, {"volume_size": 77}],
            "root_block_device": [{"volume_size": 11}],
        },
        {"ebs_block_device": [{"volume_size": 55}]},
    ]
