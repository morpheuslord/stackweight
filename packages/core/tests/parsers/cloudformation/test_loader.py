"""Reading template files: tags, lines, numbers and files that are not what they seem."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from stackweight.parsers.cloudformation.loader import TemplateError, load_template, parse_template

ALL_TAGS = """
Resources:
  A:
    Type: T
    Properties:
      Ref: !Ref B
      Att: !GetAtt B.Outputs.X
      AttList: !GetAtt [B, X]
      Sub: !Sub ['${A}', {A: 1}]
      Select: !Select [0, !GetAZs '']
      If: !If [C, !ImportValue x, !Base64 y]
      Cond: !Condition C
      Logic: [!And [], !Or [], !Not [], !Equals [1, 2]]
      Rest: [!Join [',', []], !Split [',', a], !FindInMap [a, b, c], !Cidr [a, 1, 2]]
      New: [!Length [1], !ToJsonString {a: 1}, !Transform {Name: M}]
"""


def test_short_tags_become_long_forms() -> None:
    document, _ = parse_template(ALL_TAGS)
    found = document["Resources"]["A"]["Properties"]
    assert found["Ref"] == {"Ref": "B"}
    assert found["Att"] == {"Fn::GetAtt": ["B", "Outputs.X"]}
    assert found["AttList"] == {"Fn::GetAtt": ["B", "X"]}
    assert found["Sub"] == {"Fn::Sub": ["${A}", {"A": 1}]}
    assert found["Select"] == {"Fn::Select": [0, {"Fn::GetAZs": ""}]}
    assert found["If"] == {"Fn::If": ["C", {"Fn::ImportValue": "x"}, {"Fn::Base64": "y"}]}
    assert found["Cond"] == {"Condition": "C"}
    assert [next(iter(v)) for v in found["Logic"]] == ["Fn::And", "Fn::Or", "Fn::Not", "Fn::Equals"]
    assert [next(iter(v)) for v in found["Rest"]] == [
        "Fn::Join",
        "Fn::Split",
        "Fn::FindInMap",
        "Fn::Cidr",
    ]
    assert [next(iter(v)) for v in found["New"]] == [
        "Fn::Length",
        "Fn::ToJsonString",
        "Fn::Transform",
    ]


def test_lines_of_yaml_and_json(tmp_path: Path) -> None:
    (tmp_path / "a.yaml").write_text("Resources:\n  One:\n    Type: T\n  Two:\n    Type: T\n")
    data = {"Resources": {"One": {"Type": "T", "x": 'a\\"{'}, "Two": {"Type": "T"}}}
    (tmp_path / "b.json").write_text(json.dumps(data, indent=2))
    yaml_file = load_template(tmp_path / "a.yaml", tmp_path)
    json_file = load_template(tmp_path / "b.json", tmp_path)
    assert yaml_file.origin("Resources", "Two").line == 4
    assert json_file.origin("Resources", "Two").line == 7
    assert json_file.origin("Resources", "Two").file == "b.json"


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("1.30", "1.30"),
        ("1.5", 1.5),
        ("16", 16),
        ("007", "007"),
        ("111122223333", 111122223333),
        ("yes", True),
        ("2012-10-17", "2012-10-17"),
        ("12:30", "12:30"),
        ("~", None),
    ],
)
def test_scalars_keep_what_was_written(text: str, value: object) -> None:
    document, _ = parse_template(f"Resources: {{}}\nMetadata: {{V: {text}}}\n")
    assert document["Metadata"]["V"] == value


@pytest.mark.parametrize(
    ("text", "says"),
    [
        ("Resources: [", "line"),
        ("Resources:\n  A:\n\tType: x\n", "line 3"),
        ("- a\n- b\n", ""),
        ("just text", ""),
        ('{"Resources": {"A": [}}', "line 1"),
        ("Resources: &a {A: *a}", ""),
        ("a: &a [x, x]\nb: &b [*a, *a]\nc: &c [*b, *b]\n" * 2, ""),
        ("Resources: " + "[" * 5000, ""),
    ],
)
def test_broken_templates_are_refused(text: str, says: str) -> None:
    with pytest.raises(TemplateError) as caught:
        parse_template(text)
    assert says in str(caught.value)


def test_a_yaml_bomb_is_refused_quickly() -> None:
    lines = ["a0: &a0 [x, x, x, x, x, x, x, x, x]"]
    lines += [f"a{n}: &a{n} [{', '.join([f'*a{n - 1}'] * 9)}]" for n in range(1, 12)]
    with pytest.raises(TemplateError):
        parse_template("\n".join([*lines, "Resources: {}"]))


def test_a_file_that_is_not_text(tmp_path: Path) -> None:
    (tmp_path / "a.yaml").write_bytes(b"\xff\xfe\x00Resources")
    with pytest.raises(TemplateError, match="UTF-8"):
        load_template(tmp_path / "a.yaml", tmp_path)
