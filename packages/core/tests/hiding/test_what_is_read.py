"""No password or key that stands in the code is kept in what was read."""

from __future__ import annotations

from pathlib import Path

import pytest

from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack

TERRAFORM = """\
variable "db_user" {
  default   = "postgres"
  sensitive = true
}

variable "db_hash" {
  sensitive = true
}

provider "aws" { region = "eu-west-1" }

resource "aws_db_instance" "main" {
  engine                      = "postgres"
  instance_class              = "db.t3.micro"
  username                    = var.db_user
  password                    = "hidden-1"
  manage_master_user_password = false
  tags = {
    Note   = "hash ${var.db_hash}"
    Secret = "arn:aws:secretsmanager:x"
  }
}

resource "aws_lambda_function" "api" {
  function_name = "api"
  environment {
    variables = {
      DATABASE_URL    = "postgres://app:hidden-2@db.example.com:5432/shop"
      STRIPE_API_KEY  = "hidden-3"
      TOKEN_URL       = "https://login.example.com/token"
      MAX_TOKENS      = "4000"
    }
  }
}

resource "aws_instance" "web" {
  instance_type = "t3.micro"
  user_data     = <<-EOT
    #!/bin/sh
    export DB_PASSWORD="hidden-4"
    export PORT=8080
  EOT
}

resource "aws_ecs_task_definition" "job" {
  family = "job"
  container_definitions = jsonencode([{
    name        = "job"
    image       = "example/job:1"
    environment = [{ name = "API_TOKEN", value = "hidden-5" }, { name = "MODE", value = "fast" }]
  }])
}
"""
TEMPLATE = """\
AWSTemplateFormatVersion: "2010-09-09"
Resources:
  Cache:
    Type: AWS::ElastiCache::ReplicationGroup
    Properties:
      ReplicationGroupDescription: cache
      CacheNodeType: cache.t3.micro
      AuthToken: hidden-6
"""


@pytest.fixture
def text(tmp_path: Path) -> str:
    (tmp_path / "infra").mkdir()
    (tmp_path / "infra" / "main.tf").write_text(TERRAFORM, encoding="utf-8")
    (tmp_path / "infra" / "terraform.tfvars").write_text('db_hash = "hidden-7"\n')
    (tmp_path / "cache").mkdir()
    (tmp_path / "cache" / "template.yaml").write_text(TEMPLATE, encoding="utf-8")
    return parse_stack(tmp_path, ParseOptions()).model_dump_json()


def test_no_secret_is_kept(text: str) -> None:
    assert [n for n in range(1, 8) if f"hidden-{n}" in text] == []


def test_the_rest_is_as_it_was(text: str) -> None:
    for kept in (
        "db.example.com:5432/shop",
        "https://login.example.com/token",
        "4000",
        "(script hidden: 3 lines)",
        "fast",
        "example/job:1",
        "arn:aws:secretsmanager:x",
        "STRIPE_API_KEY",
        "hash ***",
    ):
        assert kept in text, kept


def test_a_setting_that_only_looks_like_a_sensitive_value_stays(tmp_path: Path) -> None:
    """The user name is ``postgres`` and sensitive; the engine is called the same."""
    (tmp_path / "main.tf").write_text(TERRAFORM, encoding="utf-8")
    database = parse_stack(tmp_path, ParseOptions()).resource("aws_db_instance.main")
    assert database.attributes["engine"].value == "postgres"
    assert database.attributes["username"].value == "***"
    assert database.attributes["manage_master_user_password"].value is False
