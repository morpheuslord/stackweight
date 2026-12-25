"""Every intrinsic function, with known, unknown and wrong arguments."""

from __future__ import annotations

from typing import Any

import pytest
from support.templates import evaluator, node

from stackweight.models.values import Unknown
from stackweight.parsers.cloudformation.evaluator import MAX_LOOP_ITEMS
from stackweight.parsers.cloudformation.values import NO_VALUE

MAPPINGS = "{Sizes: {prod: {type: m6i.large, zones: [a, b]}, dev: {type: m6i.large, zones: [a]}}}"
CONDITIONS = """
  Prod: !Equals [!Ref Env, prod]
  Dev: !Not [!Condition Prod]
  Both: !And [!Condition Prod, !Equals [!Ref Count, "3"]]
  Either: !Or [!Condition Dev, !Condition Prod]
  Open: !Equals [!Ref Missing, x]
  AndOpen: !And [!Condition Open, !Condition Dev]
  OrOpen: !Or [!Condition Open, !Condition Prod]
  StillOpen: !And [!Condition Open, !Condition Prod]
  Loop: !Not [!Condition Loop]
"""


def value(text: str) -> Any:
    return evaluator(MAPPINGS, CONDITIONS).value(node(text))


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("!Ref Env", "prod"),
        ("{Ref: Env}", "prod"),
        ("!Sub '${Env}-${AWS::Region}-${!Literal}'", "prod-ap-south-1-${Literal}"),
        ("!Sub ['${Env}-${Own}', {Own: !Ref Count}]", "prod-3"),
        ("!Join ['-', [a, !Ref Env, 1, true]]", "a-prod-1-true"),
        ("!Join [',', !Ref Subnets]", "a,b"),
        ("!Split [',', 'a,b,c']", ["a", "b", "c"]),
        ("!Select [1, !Split [',', 'a,b,c']]", "b"),
        ("!Select ['0', !Ref Subnets]", "a"),
        ("!FindInMap [Sizes, !Ref Env, zones]", ["a", "b"]),
        ("!FindInMap [Sizes, other, type, {DefaultValue: small}]", "small"),
        ("!If [Prod, 2, 1]", 2),
        ("!If [Dev, 2, !Ref Count]", 3),
        ("!ImportValue net-vpc", "imported net-vpc"),
        ("!Base64 '#!/bin/sh'", "#!/bin/sh"),
        ("!Cidr [10.0.0.0/16, 3, 8]", ["10.0.0.0/24", "10.0.1.0/24", "10.0.2.0/24"]),
        ("!Cidr [10.0.0.0/24, '2', '5']", ["10.0.0.0/27", "10.0.0.32/27"]),
        ("!GetAZs ''", ["ap-south-1a", "ap-south-1b", "ap-south-1c"]),
        ("!GetAZs us-east-1", ["us-east-1a", "us-east-1b", "us-east-1c"]),
        ("{'Fn::Length': !Ref Subnets}", 2),
        ("{'Fn::ToJsonString': {a: [1, !Ref Env]}}", '{"a":[1,"prod"]}'),
        ("{'Fn::GetStackOutput': {StackName: net, OutputName: Vpc}}", "net/Vpc"),
        ("!Equals [a, a]", True),
        ("[1, !Ref 'AWS::Region']", [1, "ap-south-1"]),
    ],
)
def test_functions(text: str, expected: object) -> None:
    assert value(text) == expected


def test_no_value_removes_the_entry() -> None:
    assert value("{a: !Ref 'AWS::NoValue', b: [!Ref 'AWS::NoValue', x]}") == {"b": ["x"]}
    assert value("!If [Prod, !Ref 'AWS::NoValue', 1]") is NO_VALUE


@pytest.mark.parametrize(
    ("text", "reason"),
    [
        ("!Ref Missing", "Missing is not there"),
        ("!Sub 'x-${Missing}'", "Missing is not there"),
        ("!Join ['-', [a, !Ref Missing]]", "Missing is not there"),
        ("!Split [',', !Ref Missing]", "Missing is not there"),
        ("!Select [!Ref Missing, [a]]", "Missing is not there"),
        ("!Select [5, [a]]", "Fn::Select: the list has no item 5"),
        ("!Select [x, [a]]", "Fn::Select: the index is not a whole number"),
        ("!FindInMap [Sizes, other, type]", "Fn::FindInMap: map Sizes has no entry other.type"),
        ("!FindInMap [Sizes, !Ref Missing, zones]", "Missing is not there"),
        ("!If [Open, 1, 2]", "Missing is not there"),
        ("!If [Nowhere, 1, 2]", "condition Nowhere is not in the template"),
        ("!If [Prod, 1]", "Fn::If: needs a condition and two values"),
        ("!Cidr [10.0.0.0/30, 9, 1]", "Fn::Cidr: 10.0.0.0/30 has no room for 9 blocks of 1 bits"),
        ("!Cidr [10.0.0.0/16, 999999, 8]", "cannot be cut into 999999 blocks"),
        ("!Cidr [nonsense, 1, 8]", "nonsense is not an address block"),
        ("!Join [x]", "Fn::Join: needs a delimiter and a list"),
        ("!GetAtt Bucket", "Fn::GetAtt: needs a resource and an attribute"),
        ("{'Fn::Length': x}", "Fn::Length: needs a list"),
        ("{'Fn::Nothing': x}", "Fn::Nothing is not a function this version reads"),
        ("'{{resolve:ssm:/shop/size}}'", "a value in Parameter Store"),
        ("'{{resolve:secretsmanager:db:SecretString:password}}'", "a value in Secrets Manager"),
    ],
)
def test_what_is_not_known_says_why(text: str, reason: str) -> None:
    found = value(text)
    assert isinstance(found, Unknown)
    assert reason in found.reason_text()


def test_unknown_text_keeps_its_place() -> None:
    found = value("!Sub 'arn:aws:s3:::${Bucket}/*'")
    assert isinstance(found, Unknown)
    assert found.text == "arn:aws:s3:::${aws_s3_bucket.Bucket.id}/*"


def test_a_choice_that_does_not_matter_is_known() -> None:
    assert value("!If [Open, 5, 5]") == 5
    assert value("!FindInMap [Sizes, !Ref Missing, type]") == "m6i.large"


@pytest.mark.parametrize(
    ("name", "holds"),
    [
        ("Prod", True),
        ("Dev", False),
        ("Both", True),
        ("Either", True),
        ("AndOpen", False),
        ("OrOpen", True),
        ("StillOpen", None),
        ("Open", None),
        ("Loop", None),
    ],
)
def test_conditions(name: str, holds: bool | None) -> None:
    found = evaluator(MAPPINGS, CONDITIONS).condition(name)
    assert (None if isinstance(found, Unknown) else found) is holds


def test_loops_unroll_and_nest() -> None:
    body = node(
        "{'Fn::ForEach::Env': [E, [one, two-x], {'Q${E}': {Name: !Ref E}, 'R&{E}': '${E}',"
        " 'Fn::ForEach::Side': [S, [L, R], {'N${S}&{E}': '${S}${E}'}]}]}"
    )
    found = evaluator().expanded(body)
    assert found == {
        "Qone": {"Name": "one"},
        "Rone": "one",
        "NLone": "Lone",
        "NRone": "Rone",
        "Qtwo-x": {"Name": "two-x"},
        "Rtwox": "two-x",
        "NLtwox": "Ltwo-x",
        "NRtwox": "Rtwo-x",
    }


def test_a_huge_loop_stops() -> None:
    items = ", ".join(f"i{n}" for n in range(200))
    inner = f"{{'Fn::ForEach::B': [B, [{items}], {{'N${{A}}${{B}}': 1}}]}}"
    text = f"{{'Fn::ForEach::C': [C, [{items}], {{'Fn::ForEach::A': [A, [{items}], {inner}]}}]}}"
    assert len(evaluator().expanded(node(text))) <= MAX_LOOP_ITEMS


def test_an_included_fragment_is_put_in_place() -> None:
    body = node(
        "{A: 1, 'Fn::Transform': {Name: 'AWS::Include', Parameters: {Location: s3://b/x.yaml}}}"
    )
    assert evaluator().expanded(body) == {"A": 1, "Included": "s3://b/x.yaml"}


def test_deep_nesting_is_cut_off() -> None:
    deep: Any = "x"
    for _ in range(150):
        deep = {"Fn::Base64": deep}
    found = evaluator().value(deep)
    assert isinstance(found, Unknown)
    assert "levels deep" in found.reason_text()


def test_ids_joined_by_a_comma_can_be_split_again() -> None:
    found = value("!Split [',', !Sub '${Bucket},${A.Arn},c']")
    assert [getattr(f, "text", f) for f in found] == [
        "${aws_s3_bucket.Bucket.id}",
        "${A.Arn}",
        "c",
    ]
    assert found[1].reasons == {"known after apply: A"}
    whole = value("!Split [':', !GetAtt A.Arn]")
    assert isinstance(whole, Unknown)
