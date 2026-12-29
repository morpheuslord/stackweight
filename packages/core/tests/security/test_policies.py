"""Who a resource policy lets in, one condition at a time, and what stays as it was before."""

from __future__ import annotations

from typing import Any

import pytest

from stackweight.security.assets import Asset
from stackweight.security.policies import doors

HALVES = ["0.0.0.0/1", "128.0.0.0/1"]
OFFICE = ["203.0.113.0/24"]


def _asset(arn: str, **metadata: Any) -> Asset:
    row = {"id": "x", "arn": arn, "name": "x", "provider": "AWS", "metadata": metadata}
    found = Asset.of(row)
    assert found is not None
    return found


def _queue(*statements: dict[str, Any] | None) -> bool | None:
    listed = None if None in statements else list(statements)
    said = doors(_asset("arn:aws:sqs:eu-west-1:1:q", public_statements=listed))
    assert said is not None
    return said[0].address


def _says(effect: str = "Allow", /, *actions: str, **operators: dict[str, list[str]]) -> Any:
    named = list(actions) or ["sqs:SendMessage"]
    return {"effect": effect, "actions": named, "conditions": operators}


@pytest.mark.parametrize(
    ("operator", "key", "values", "lets"),
    [
        ("IpAddress", "aws:SourceIp", OFFICE, False),
        ("IpAddress", "aws:SourceIp", HALVES, True),
        ("NotIpAddress", "aws:SourceIp", OFFICE, True),
        ("NotIpAddress", "aws:SourceIp", HALVES, False),
        ("Bool", "aws:SecureTransport", ["true"], True),
        ("StringEquals", "aws:PrincipalOrgID", ["o-1"], False),
        ("StringNotEquals", "aws:PrincipalOrgID", ["o-1"], True),
        ("StringEqualsIfExists", "aws:PrincipalOrgID", ["o-1"], True),
        ("ForAnyValue:StringLike", "aws:PrincipalOrgPaths", ["o-1/*"], False),
        ("ForAllValues:StringLike", "aws:PrincipalOrgPaths", ["o-1/*"], True),
        ("ArnLike", "aws:SourceArn", ["arn:aws:s3:::b"], False),
        ("StringEquals", "aws:SourceVpce", ["vpce-1"], False),
        ("Null", "aws:PrincipalOrgID", ["true"], True),
        ("Null", "aws:PrincipalOrgID", ["false"], False),
        ("StringLike", "aws:PrincipalArn", ["*"], None),
        ("StringEquals", "aws:SomethingNew", ["x"], None),
    ],
)
def test_what_a_condition_says_to_a_stranger(
    operator: str, key: str, values: list[str], lets: bool | None
) -> None:
    assert _queue(_says("Allow", **{operator: {key: values}})) is lets


def test_a_refusal_wins_for_the_actions_that_it_names() -> None:
    allow = _says("Allow", "sqs:SendMessage")
    assert _queue(allow, _says("Deny", "sqs:*")) is False
    assert _queue(allow, _says("Deny", "sqs:DeleteQueue")) is True
    assert _queue(allow, {**_says("Deny"), "actions": [], "not_actions": ["sqs:Get*"]}) is False
    assert _queue(allow, {**_says("Deny", "sqs:*"), "not_principal": True}) is False
    plain = {"Bool": {"aws:SecureTransport": ["false"]}}
    assert _queue(allow, _says("Deny", "sqs:*", **plain)) is True, "they use HTTPS"
    strange = {"StringEquals": {"aws:SomethingNew": ["x"]}}
    assert _queue(allow, _says("Deny", "sqs:*", **strange)) is None


def test_no_statement_is_closed_and_an_unread_policy_is_not_known() -> None:
    assert _queue() is False
    assert _queue(None) is None


def test_a_file_of_an_older_cloudg_is_left_to_its_own_mark() -> None:
    assert doors(_asset("arn:aws:sqs:eu-west-1:1:q", policy_allows_public=True)) is None
    assert doors(_asset("arn:aws:s3:::b")) is None


@pytest.mark.parametrize(
    ("blocks", "lets"),
    [
        ({}, True),
        ({"BlockPublicPolicy": True, "BlockPublicAcls": True}, True),
        ({"RestrictPublicBuckets": True}, True),
        ({"RestrictPublicBuckets": True, "IgnorePublicAcls": True}, False),
    ],
)
def test_a_bucket_is_closed_only_when_both_its_ways_in_are(
    blocks: dict[str, bool], lets: bool
) -> None:
    bucket = _asset(
        "arn:aws:s3:::b",
        public_statements=[_says("Allow", "s3:GetObject")],
        acl_allows_public=["READ"],
        account_public_access_block=blocks,
    )
    said = doors(bucket)
    assert said is not None
    assert said[0].address is lets


def test_a_private_api_is_closed() -> None:
    arn = "arn:aws:apigateway:eu-west-1::/restapis/a1"
    said = doors(_asset(arn, public_statements=[], endpoint_types=["PRIVATE"]))
    assert said is not None
    assert said[0].address is False
