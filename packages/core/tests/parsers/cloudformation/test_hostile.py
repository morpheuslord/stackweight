"""Templates made to hang or fill the parser, and one that is only very large."""

from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any

import pytest
from support.templates import by_address, codes, parse, value

from stackweight.parsers.cloudformation.values import MAX_TEXT


def stack_of(resources: dict[str, Any], **sections: Any) -> dict[str, str]:
    return {"t.json": json.dumps({"Resources": resources, **sections})}


def queue(name: object) -> dict[str, Any]:
    return {"Type": "AWS::SQS::Queue", "Properties": {"QueueName": name}}


def test_values_that_refer_to_each_other_end(tmp_path: Path) -> None:
    files = {
        "main.yaml": """
            Parameters: {P: {Type: String, Default: !Ref P}}
            Conditions: {A: !Condition B, B: !Not [!Condition A]}
            Resources:
              One:
                Type: AWS::CloudFormation::Stack
                Properties: {TemplateURL: n.yaml, Parameters: {In: !GetAtt Two.Outputs.Out}}
              Two:
                Type: AWS::CloudFormation::Stack
                Properties: {TemplateURL: n.yaml, Parameters: {In: !GetAtt One.Outputs.Out}}
              Queue: {Type: AWS::SQS::Queue, Condition: A, Properties: {QueueName: !Ref P}}
        """,
        "n.yaml": """
            Parameters: {In: {Type: String}}
            Resources: {Queue: {Type: AWS::SQS::Queue, Properties: {QueueName: !Ref In}}}
            Outputs: {Out: {Value: !Ref In}}
        """,
    }
    found = by_address(parse(tmp_path, files))
    assert sorted(found) == [
        "One.aws_sqs_queue.Queue",
        "Two.aws_sqs_queue.Queue",
        "aws_sqs_queue.Queue",
    ]
    reason = found["One.aws_sqs_queue.Queue"].attributes["name"].reason
    assert reason is not None
    assert "depends on itself" in reason


def test_text_that_grows_without_end_is_cut_off(tmp_path: Path) -> None:
    # Each output doubles the one before it, forty times over.
    text: Any = "x" * 1000
    nested = {"Parameters": {"In": {"Type": "String"}}, "Resources": {"Q": queue({"Ref": "In"})}}
    nested["Outputs"] = {"Out": {"Value": {"Fn::Sub": "${In}${In}"}}}  # type: ignore[assignment]
    stacks = {}
    for level in range(40):
        stacks[f"S{level}"] = {
            "Type": "AWS::CloudFormation::Stack",
            "Properties": {"TemplateURL": "n.json", "Parameters": {"In": text}},
        }
        text = {"Fn::GetAtt": [f"S{level}", "Outputs.Out"]}
    files = {**stack_of(stacks), "n.json": json.dumps(nested)}
    stack = parse(tmp_path, files)
    sizes = [len(str(r.attributes["name"].value)) for r in stack.resources]
    assert max(sizes) <= MAX_TEXT
    last = by_address(stack)["S39.aws_sqs_queue.Q"].attributes["name"]
    assert last.reason == f"text longer than {MAX_TEXT} characters"


def test_loops_inside_loops_stop(tmp_path: Path) -> None:
    items = [f"i{n}" for n in range(300)]
    inner = {"Fn::ForEach::B": ["B", items, {"Q${A}${B}": queue("x")}]}
    resources = {"Fn::ForEach::A": ["A", items, inner]}
    started = time.monotonic()
    stack = parse(tmp_path, stack_of(resources, Transform="AWS::LanguageExtensions"))
    assert len(stack.resources) <= 20_000
    assert time.monotonic() - started < 60
    assert "too_many_loop_items" in codes(stack)


@pytest.mark.parametrize(
    "resources",
    [
        [],
        "text",
        {"A": None, "B": "x", "C": [], "D": {}, "E": {"Type": 5}, "F": {"Type": "AWS::S3::Bucket"}},
        {"A": {"Type": "AWS::S3::Bucket", "Properties": "x", "Metadata": [], "DependsOn": {}}},
        {"A": {"Type": "AWS::S3::Bucket", "Condition": ["x"], "DeletionPolicy": 1}},
        {"A": {"Type": "AWS::EC2::Instance", "Properties": {"BlockDeviceMappings": {"a": 1}}}},
        {"A": {"Type": "AWS::EC2::Instance", "Properties": {"Tags": "x", "SubnetId": [1, {}]}}},
        {"A": {"Type": "AWS::Serverless::Function", "Properties": {"Events": 3, "Policies": {}}}},
        {"A": {"Type": "AWS::CloudFormation::Stack", "Properties": {"TemplateURL": {"a": 1}}}},
        {"A": {"Type": "AWS::CloudFormation::StackSet", "Properties": {"TemplateBody": "- ["}}},
        {"A": {"Type": "AWS::ECS::TaskDefinition", "Properties": {"ContainerDefinitions": "x"}}},
        {"A": {"Type": "AWS::IAM::Role", "Properties": {"Policies": [1, {"PolicyDocument": 1}]}}},
        {"A": {"Type": "AWS::Route53::RecordSetGroup", "Properties": {"RecordSets": [1, "x"]}}},
        {"A b/c": {"Type": "AWS::S3::Bucket"}, "": {"Type": "AWS::S3::Bucket"}},
    ],
)
def test_shapes_nobody_would_write(tmp_path: Path, resources: object) -> None:
    text = json.dumps({"AWSTemplateFormatVersion": "2010-09-09", "Resources": resources})
    parse(tmp_path, {"t.json": text})


@pytest.mark.parametrize(
    "section",
    ["Parameters", "Mappings", "Conditions", "Outputs", "Transform", "Globals", "Metadata"],
)
@pytest.mark.parametrize("content", [None, 1, "x", ["x", {"Name": 1}], {"A": None, "B": [1]}])
def test_sections_nobody_would_write(tmp_path: Path, section: str, content: object) -> None:
    resources = {
        "Q": {**queue({"Ref": "A"}), "Condition": "A"},
        "R": queue({"Fn::FindInMap": ["A", "B", "C"]}),
        "F": {"Type": "AWS::Serverless::Function", "Properties": {}},
    }
    parse(tmp_path, stack_of(resources, **{section: content}))


def large(count: int) -> str:
    """Return a template with ``count`` resources that refer to each other."""
    out = [
        "Parameters: {Size: {Type: String, Default: t3.micro}}",
        'Conditions: {Small: !Equals [!Ref Size, "t3.micro"]}',
        "Resources:",
        "  Vpc: {Type: AWS::EC2::VPC, Properties: {CidrBlock: 10.0.0.0/8}}",
    ]
    for n in range((count - 1) // 5):
        out.append(f"""\
  Subnet{n}:
    Type: AWS::EC2::Subnet
    Properties:
      VpcId: !Ref Vpc
      CidrBlock: !Select [{n % 200}, !Cidr [10.0.0.0/16, 200, 8]]
      AvailabilityZone: !Sub "${{AWS::Region}}a"
  Role{n}:
    Type: AWS::IAM::Role
    Properties:
      AssumeRolePolicyDocument:
        Statement:
          - {{Effect: Allow, Principal: {{Service: ec2.amazonaws.com}}, Action: sts:AssumeRole}}
      Policies:
        - PolicyName: read
          PolicyDocument:
            Statement: [{{Effect: Allow, Action: "s3:*", Resource: !Sub "${{Bucket{n}.Arn}}/*"}}]
  Bucket{n}:
    Type: AWS::S3::Bucket
    Properties: {{BucketName: !Sub "b-{n}-${{AWS::Region}}", Tags: [{{Key: n, Value: "{n}"}}]}}
  Web{n}:
    Type: AWS::EC2::Instance
    DependsOn: Bucket{n}
    Properties:
      InstanceType: !Ref Size
      ImageId: ami-0f58b397bc5c1f2e8
      SubnetId: !Ref Subnet{n}
      Tags: [{{Key: Name, Value: !Join ["-", [web, "{n}"]]}}]
  Queue{n}:
    Type: AWS::SQS::Queue
    Properties: {{QueueName: !If [Small, "small-{n}", "large-{n}"]}}""")
    return "\n".join(out) + "\n"


@pytest.mark.parametrize(
    "path",
    ["a\0b.yaml", "\ud800.yaml", "x" * 5000, "../" * 3000 + "x"],
    ids=["nul", "surrogate", "long", "deep"],
)
def test_paths_no_file_system_takes(tmp_path: Path, path: str) -> None:
    nested = {"Type": "AWS::CloudFormation::Stack", "Properties": {"TemplateURL": path}}
    stack = parse(tmp_path, json.dumps({"Resources": {"App": nested}}))
    assert codes(stack) == ["nested_template_missing"]


def test_a_very_long_location_is_read_at_once(tmp_path: Path) -> None:
    nested = {"Type": "AWS::CloudFormation::Stack", "Properties": {"TemplateURL": "x" * 200_000}}
    started = time.process_time()
    stack = parse(tmp_path, json.dumps({"Resources": {"App": nested}}))
    assert codes(stack) == ["nested_template_missing"]
    assert time.process_time() - started < 10


def test_halves_of_characters(tmp_path: Path) -> None:
    stack = parse(tmp_path, stack_of({"Half": queue("a\ud800b"), "Pair": queue("\ud83d\ude80")}))
    stack.model_dump_json()
    found = by_address(stack)
    assert value(found["aws_sqs_queue.Half"], "name") == "a\ufffdb"
    assert value(found["aws_sqs_queue.Pair"], "name") == "\U0001f680"


def test_lists_of_a_launch_template_that_are_not_known(tmp_path: Path) -> None:
    template = {
        "Type": "AWS::EC2::LaunchTemplate",
        "Properties": {"LaunchTemplateData": {"TagSpecifications": {"Ref": "Given"}}},
    }
    given = {"Given": {"Type": "String"}}
    stack = parse(tmp_path, json.dumps({"Parameters": given, "Resources": {"Web": template}}))
    assert [r.type for r in stack.resources] == ["aws_launch_template"]


@pytest.mark.perf
def test_five_thousand_resources_parse_in_seconds(tmp_path: Path) -> None:
    text = large(5001)
    started = time.process_time()
    stack = parse(tmp_path, {"large.yaml": text})
    took = time.process_time() - started
    found = by_address(stack)
    assert len(found) == 5001
    assert value(found["aws_subnet.Subnet7"], "cidr_block") == "10.0.7.0/24"
    assert took < 15, f"took {took:.1f} s"
