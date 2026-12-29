"""A policy document is worked out from its code; AWS is asked for nothing."""

from __future__ import annotations

import json
from pathlib import Path

from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack

CODE = """
provider "aws" { region = "us-east-1" }
data "aws_caller_identity" "me" {}
resource "aws_s3_bucket" "b" { bucket = "logs" }
data "aws_iam_policy_document" "assume" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}
data "aws_iam_policy_document" "base" {
  statement {
    sid       = "Own"
    actions   = ["s3:GetObject", "s3:ListBucket"]
    resources = ["arn:aws:s3:::home/&{aws:username}/*"]
    condition {
      test     = "Bool"
      variable = "aws:SecureTransport"
      values   = ["true"]
    }
  }
}
data "aws_iam_policy_document" "more" {
  source_policy_documents = [data.aws_iam_policy_document.base.json]
  statement {
    effect    = "Deny"
    actions   = ["s3:*"]
    resources = ["arn:aws:s3:::x-${data.aws_caller_identity.me.account_id}"]
  }
}
resource "aws_iam_role" "r" { assume_role_policy = data.aws_iam_policy_document.assume.json }
resource "aws_iam_policy" "own" { policy = data.aws_iam_policy_document.base.json }
resource "aws_iam_policy" "more" { policy = data.aws_iam_policy_document.more.json }
"""


def test_the_json_is_what_the_provider_writes(tmp_path: Path) -> None:
    (tmp_path / "main.tf").write_text(CODE, encoding="utf-8")
    stack = parse_stack(tmp_path, ParseOptions())
    found = {r.address: r for r in stack.resources}
    trust = found["aws_iam_role.r"].attributes["assume_role_policy"]
    assert json.loads(str(trust.value)) == {
        "Version": "2012-10-17",
        "Statement": [
            {
                "Effect": "Allow",
                "Action": "sts:AssumeRole",
                "Principal": {"Service": "ec2.amazonaws.com"},
            }
        ],
    }
    own = json.loads(str(found["aws_iam_policy.own"].attributes["policy"].value))
    assert own["Statement"] == [
        {
            "Sid": "Own",
            "Effect": "Allow",
            "Action": ["s3:GetObject", "s3:ListBucket"],
            "Resource": "arn:aws:s3:::home/${aws:username}/*",
            "Condition": {"Bool": {"aws:SecureTransport": "true"}},
        }
    ]


def test_only_the_account_id_is_not_known(tmp_path: Path) -> None:
    (tmp_path / "main.tf").write_text(CODE, encoding="utf-8")
    stack = parse_stack(tmp_path, ParseOptions())
    (more,) = [r for r in stack.resources if r.address == "aws_iam_policy.more"]
    policy = more.attributes["policy"]
    assert policy.is_unknown
    assert policy.reason == "data source requires live lookup: aws_caller_identity"
    assert [s["Effect"] for s in json.loads(str(policy.value))["Statement"]] == ["Allow", "Deny"]
    reasons = {u.reason for u in stack.unknowns}
    assert not any("aws_iam_policy_document" in r for r in reasons)
