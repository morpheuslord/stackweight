"""Which files are CloudFormation templates and CDK apps, and which only look like it."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from support.templates import write

from stackweight.ingest.archive import extract_archive
from stackweight.ingest.cloudformation import is_template
from stackweight.ingest.inventory import detect_stack
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack

TEMPLATE = "AWSTemplateFormatVersion: '2010-09-09'\nResources: {Q: {Type: AWS::SQS::Queue}}\n"
MANIFEST = '{"version": "48.0.0", "artifacts": {"A": {"type": "aws:cloudformation:stack"}}}'


@pytest.mark.parametrize(
    ("text", "found"),
    [
        (TEMPLATE, True),
        ("Resources:\n  Q:\n    Type: AWS::SQS::Queue\n", True),
        ("Transform: AWS::Serverless-2016-10-31\nResources:\n  Q:\n    Type: 'AWS::X::Y'\n", True),
        ('{"Resources": {"Q": {"Type": "AWS::SQS::Queue"}}}', True),
        ('{\n "AWSTemplateFormatVersion": "2010-09-09", "Resources": {,}}', True),
        ("- hosts: all\n  tasks:\n    - cloudformation: {template: a.yaml}\n", False),
        ("apiVersion: v1\nkind: Pod\nspec:\n  Resources: 1\n", False),
        ('{"$schema": "https://schema.management.azure.com/x", "resources": []}', False),
        ("Resources:\n  - a\n  - b\n", False),
        ('{"Policy": "Resources", "Type": "AWS::x"}', False),
        ("", False),
        (None, False),
    ],
)
def test_what_a_template_looks_like(text: str | None, found: bool) -> None:
    assert is_template(text) is found


def test_templates_are_roots_unless_nested_or_copied(tmp_path: Path) -> None:
    nest = "Resources:\n  N:\n    Type: AWS::CloudFormation::Stack\n    Properties:\n"
    write(
        tmp_path,
        {
            "main.yaml": f"{nest}      TemplateURL: https://b.s3.amazonaws.com/x/nested/vpc.yaml\n",
            "nested/vpc.yaml": TEMPLATE,
            "other.template": TEMPLATE,
            ".aws-sam/build/template.yaml": TEMPLATE,
            "node_modules/lib/example.yaml": TEMPLATE,
            "values.yaml": "a: 1\n",
        },
    )
    found = detect_stack(tmp_path)
    assert found.kind == "cloudformation"
    assert found.roots == {"cloudformation": [Path("main.yaml"), Path("other.template")]}


def test_a_nested_template_is_no_root_wherever_its_location_is_written(tmp_path: Path) -> None:
    long = {f"Output{n}": {"Value": "a value of some length"} for n in range(40)}
    names = {f"Out{n}": {"Fn::GetAtt": ["Net", f"Outputs.Out{n}"]} for n in range(40)}
    locations = {
        "Net": "https://b.s3.amazonaws.com/x/net.yaml",
        "App": {"Ref": "AppTemplate"},
        "Web": {"Fn::Sub": ["https://${Bucket}/${Name}.yaml", {"Name": "web"}]},
        "Data": {"Fn::Join": ["/", ["https:/", {"Ref": "Bucket"}, "data.yaml"]]},
        "Logs": {"Fn::If": ["Live", {"Fn::FindInMap": ["Files", "prod", "logs"]}, "test.yaml"]},
        "Near": "./near.yaml",
    }
    main = {
        "Parameters": {"Bucket": {"Type": "String"}, "AppTemplate": {"Default": "v2/app.yaml"}},
        "Mappings": {"Files": {"prod": {"logs": "logs.yaml"}}},
        "Conditions": {"Live": {"Fn::Equals": ["a", "a"]}},
        "Resources": {
            name: {
                "Type": "AWS::CloudFormation::Stack",
                "Properties": {"Parameters": names, "TemplateURL": location},
            }
            for name, location in locations.items()
        },
        "Outputs": long,
    }
    nested = ("net", "app", "web", "data", "logs", "test", "near")
    write(tmp_path, {f"{name}.yaml": TEMPLATE for name in nested})
    write(tmp_path, {"other/near.yaml": TEMPLATE})
    for indent in (None, 1):  # on one line, and with the location at the end of a stack
        write(tmp_path, {"main.json": json.dumps(main, indent=indent)})
        found = detect_stack(tmp_path)
        assert found.roots == {"cloudformation": [Path("main.json"), Path("other/near.yaml")]}


def test_a_built_sam_template_counts_on_its_own(tmp_path: Path) -> None:
    write(tmp_path, {".aws-sam/build/template.yaml": TEMPLATE})
    assert detect_stack(tmp_path).roots == {
        "cloudformation": [Path(".aws-sam/build/template.yaml")]
    }


@pytest.mark.parametrize(
    ("files", "root"),
    [
        ({"cdk.json": "{}", "cdk.out/manifest.json": MANIFEST}, "."),
        ({"infra/cdk.json": "{}"}, "infra"),
        ({"cdk.out/manifest.json": MANIFEST}, "."),
        ({"manifest.json": MANIFEST}, "."),
        ({"infra/cdk.out/manifest.json": '{"artifacts": {'}, "infra"),
    ],
)
def test_cdk_apps_keep_their_templates(tmp_path: Path, files: dict[str, str], root: str) -> None:
    folder = next((str(Path(f).parent) for f in files if f.endswith("manifest.json")), ".")
    write(tmp_path, {**files, f"{folder}/A.template.json": '{"Resources": {}}'})
    found = detect_stack(tmp_path)
    assert (found.kind, found.roots) == ("cdk", {"cdk": [Path(root)]})


def test_a_web_app_manifest_is_no_cdk_app(tmp_path: Path) -> None:
    write(tmp_path, {"manifest.json": '{"name": "app", "icons": []}', "t.yaml": TEMPLATE})
    assert detect_stack(tmp_path).kind == "cloudformation"


def test_an_upload_may_hold_several_frameworks(tmp_path: Path) -> None:
    write(
        tmp_path,
        {
            "tf/main.tf": 'resource "aws_sqs_queue" "q" {\n  name = "tf"\n}\n',
            "cfn/queue.yaml": TEMPLATE,
        },
    )
    stack = parse_stack(tmp_path, ParseOptions())
    assert stack.stack_kind == "mixed"
    assert sorted(r.address for r in stack.resources) == [
        "aws_sqs_queue.q",
        "cloudformation.aws_sqs_queue.Q",
    ]


def test_values_reach_the_framework_that_takes_them(tmp_path: Path) -> None:
    write(
        tmp_path,
        {
            "tf/main.tf": (
                'variable "name" {}\nresource "aws_sqs_queue" "q" {\n  name = var.name\n}\n'
            ),
            "cfn/queue.yaml": (
                "Parameters: {Label: {Type: String}, Days: {Type: Number}}\n"
                "Resources:\n  Q:\n    Type: AWS::SQS::Queue\n"
                "    Properties: {QueueName: !Ref Label, MessageRetentionPeriod: !Ref Days}\n"
            ),
            "cfn/live.yaml": "Days: 86400\n",
        },
    )
    options = ParseOptions(
        var_overrides={"name": "tf", "Label": "cfn", "AWS::Region": "eu-west-1"},
        var_files=(Path("live.yaml"),),
    )
    stack = parse_stack(tmp_path, options)
    assert stack.warnings == []
    found = {r.address: r.attributes for r in stack.resources}
    assert found["aws_sqs_queue.q"]["name"].value == "tf"
    assert found["cloudformation.aws_sqs_queue.Q"]["name"].value == "cfn"
    assert found["cloudformation.aws_sqs_queue.Q"]["message_retention_seconds"].value == 86400


def test_a_zip_keeps_what_the_parsers_read(tmp_path: Path) -> None:
    import zipfile

    archive = tmp_path / "s.zip"
    with zipfile.ZipFile(archive, "w") as out:
        out.writestr("template.yaml", TEMPLATE)
        out.writestr("samconfig.toml", '[default.deploy.parameters]\nregion = "eu-north-1"\n')
        out.writestr("src/app.py", "print(1)")
    extract_archive(archive, tmp_path / "out")
    (queue,) = parse_stack(tmp_path / "out", ParseOptions()).resources
    assert queue.placement.region.value == "eu-north-1"
