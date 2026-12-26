"""CDK apps: assemblies, stages, assets, construct paths and apps that were not synthesised."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from support.templates import by_address, codes, parse, value

BUCKET = {
    "Type": "AWS::S3::Bucket",
    "Properties": {"BucketName": "x"},
    "Metadata": {"aws:cdk:path": "Site/Assets/Resource"},
}


def manifest(**artifacts: Any) -> str:
    return json.dumps({"version": "48.0.0", "artifacts": artifacts})


def stack_of(file: str, environment: str, **more: Any) -> dict[str, Any]:
    return {
        "type": "aws:cloudformation:stack",
        "environment": environment,
        "properties": {"templateFile": file, **more},
    }


def template(**resources: Any) -> str:
    return json.dumps({"Resources": resources})


def test_region_account_and_construct_path(tmp_path: Path) -> None:
    files = {
        "cdk.json": '{"app": "node bin/app.js"}',
        "cdk.out/manifest.json": manifest(
            Site=stack_of("Site.template.json", "aws://111122223333/eu-central-1")
        ),
        "cdk.out/Site.template.json": template(
            Assets5F2A={
                **BUCKET,
                "Properties": {"BucketName": {"Fn::Sub": "a-${AWS::AccountId}-${AWS::StackName}"}},
            }
        ),
    }
    stack = parse(tmp_path, files, variables={})
    assert (stack.stack_kind, codes(stack)) == ("cdk", [])
    bucket = by_address(stack)["aws_s3_bucket.Site/Assets"]
    assert value(bucket, "bucket") == "a-111122223333-Site"
    assert bucket.placement.region.value == "eu-central-1"


def test_an_open_environment_asks_for_the_region(tmp_path: Path) -> None:
    files = {
        "manifest.json": manifest(Site=stack_of("S.json", "aws://unknown-account/unknown-region")),
        "S.json": template(Q=BUCKET),
    }
    stack = parse(tmp_path / "cdk.out", files, variables={})
    assert [u.variable for u in stack.unknowns] == ["AWS::Region"]
    again = parse(tmp_path / "cdk.out", files)
    assert again.resources[0].placement.region.value == "ap-south-1"


def test_stages_are_nested_assemblies(tmp_path: Path) -> None:
    def stage(name: str, region: str) -> dict[str, str]:
        folder = f"cdk.out/assembly-{name}"
        return {
            f"{folder}/manifest.json": manifest(
                **{f"{name}Site": stack_of("Site.template.json", f"aws://1/{region}")}
            ),
            f"{folder}/Site.template.json": template(
                A={**BUCKET, "Metadata": {"aws:cdk:path": f"{name}/Site/Assets/Resource"}}
            ),
        }

    nested = {
        f"assembly-{n}": {
            "type": "cdk:cloud-assembly",
            "properties": {"directoryName": f"assembly-{n}"},
        }
        for n in ("Beta", "Prod")
    }
    files = {"cdk.out/manifest.json": manifest(**nested)}
    files |= stage("Beta", "eu-west-1") | stage("Prod", "us-east-1")
    found = by_address(parse(tmp_path, files, variables={}))
    assert {a: r.placement.region.value for a, r in found.items()} == {
        "aws_s3_bucket.Beta/Site/Assets": "eu-west-1",
        "aws_s3_bucket.Prod/Site/Assets": "us-east-1",
    }


def test_nested_stacks_are_found_as_assets(tmp_path: Path) -> None:
    url = {"Fn::Sub": "https://s3.${AWS::Region}.amazonaws.com/cdk-assets/abc123.json"}
    path = {"aws:cdk:path": "Site/Part.NestedStack/Part.NestedStackResource"}
    files = {
        "cdk.out/manifest.json": manifest(Site=stack_of("Site.template.json", "aws://1/eu-west-1")),
        "cdk.out/Site.template.json": template(
            Part={
                "Type": "AWS::CloudFormation::Stack",
                "Properties": {"TemplateURL": url},
                "Metadata": {**path, "aws:asset:path": "SitePart.nested.template.json"},
            }
        ),
        "cdk.out/SitePart.nested.template.json": template(
            Q={**BUCKET, "Metadata": {"aws:cdk:path": "Site/Part/Bucket/Resource"}}
        ),
    }
    stack = parse(tmp_path, files, variables={})
    assert list(by_address(stack)) == ["aws_s3_bucket.Site/Part/Bucket"]


def test_without_cdk_out_it_says_what_to_run(tmp_path: Path) -> None:
    stack = parse(tmp_path, {"app/cdk.json": '{"app": "python3 app.py"}', "app/app.py": "x"})
    (warning,) = stack.warnings
    assert warning.code == "cdk_not_synthesised"
    assert warning.origin is not None
    assert warning.origin.file == "app/cdk.json"
    assert "cdk synth" in warning.message
    assert "cdk.out" in warning.message


def test_lookups_that_did_not_run_are_named(tmp_path: Path) -> None:
    data = json.loads(manifest(Site=stack_of("S.json", "aws://1/eu-west-1")))
    data["missing"] = [
        {
            "key": "vpc-provider:account=1",
            "provider": "vpc-provider",
            "props": {"account": "1", "region": "eu-west-1"},
        }
    ]
    files = {"cdk.out/manifest.json": json.dumps(data), "cdk.out/S.json": template(Q=BUCKET)}
    stack = parse(tmp_path, files, variables={})
    (warning,) = stack.warnings
    assert "vpc" in warning.message


def test_broken_assemblies(tmp_path: Path) -> None:
    files = {
        "a/cdk.out/manifest.json": '{"version": "48.0.0", "artifacts": [',
        "b/cdk.out/manifest.json": manifest(
            Up=stack_of("../../../etc/passwd", "aws://1/eu-west-1"),
            Gone=stack_of("gone.json", "aws://1/eu-west-1"),
            Odd={"type": 5},
            Loop={"type": "cdk:cloud-assembly", "properties": {"directoryName": "."}},
        ),
    }
    stack = parse(tmp_path, files, variables={})
    assert stack.resources == []
    assert "template_missing" in codes(stack)
    assert "cdk_manifest_unreadable" in codes(stack)
