"""Atheris fuzz target: the CloudFormation, SAM and CDK parsers never raise on hostile input.

Plain bytes hardly ever make a template, so half of the runs build one from the data: real type
names, functions in the long form, and values of any kind in any place.
"""

import json
import sys
import tempfile
from pathlib import Path
from typing import Any

import atheris

with atheris.instrument_imports():
    from stackweight.parsers.base import ParseOptions
    from stackweight.parsers.cloudformation.cdk import CdkParser
    from stackweight.parsers.cloudformation.mappings import builtin_mappings
    from stackweight.parsers.cloudformation.parser import CloudFormationParser
    from stackweight.parsers.mapped.build import type_paths

TEMPLATES = CloudFormationParser()
APPS = CdkParser()
MAPPINGS = builtin_mappings()
SAM = ("Function", "Api", "HttpApi", "SimpleTable", "StateMachine", "Connector", "Application")
TYPES = sorted(
    [*MAPPINGS.types(), *(f"AWS::Serverless::{n}" for n in SAM), "AWS::CloudFormation::Stack"]
)
FUNCTIONS = [
    "Ref",
    "Condition",
    "Fn::GetAtt",
    "Fn::Sub",
    "Fn::Join",
    "Fn::Split",
    "Fn::Select",
    "Fn::FindInMap",
    "Fn::If",
    "Fn::Cidr",
    "Fn::Base64",
    "Fn::GetAZs",
    "Fn::ImportValue",
    "Fn::Equals",
    "Fn::And",
    "Fn::Or",
    "Fn::Not",
    "Fn::Length",
    "Fn::ToJsonString",
    "Fn::Transform",
    "Fn::ForEach::Loop",
]
NAMES = (
    "A",
    "B",
    "C",
    "AWS::Region",
    "AWS::NoValue",
    "A.Arn",
    "\ud800",
    "${A}-${B.Arn}",
    "10.0.0.0/16",
)
SAM_PROPERTIES = ("Events", "Policies", "Auth", "Runtime", "Tags", "Definition", "TemplateURL")
MAX_DEPTH = 5


def _value(fdp: atheris.FuzzedDataProvider, depth: int) -> Any:  # noqa: ANN401
    kind = fdp.ConsumeIntInRange(0, 8 if depth < MAX_DEPTH else 4)
    if kind == 0:
        return fdp.PickValueInList(list(NAMES))
    if kind == 1:
        return fdp.ConsumeUnicodeNoSurrogates(12)
    if kind == 2:
        return fdp.ConsumeInt(5)
    if kind == 3:
        return fdp.ConsumeBool()
    if kind == 4:
        return None
    count = fdp.ConsumeIntInRange(0, 4)
    if kind == 5:
        return [_value(fdp, depth + 1) for _ in range(count)]
    if kind in (6, 7):
        name = fdp.PickValueInList(FUNCTIONS)
        given = [_value(fdp, depth + 1) for _ in range(count)]
        return {name: given if fdp.ConsumeBool() else _value(fdp, depth + 1)}
    return {fdp.ConsumeUnicodeNoSurrogates(6): _value(fdp, depth + 1) for _ in range(count)}


def _properties(fdp: atheris.FuzzedDataProvider, type_: str) -> Any:  # noqa: ANN401
    """Return values at some of the paths the mapping of ``type_`` reads."""
    found = MAPPINGS.get(type_)
    if found is None or fdp.ConsumeIntInRange(0, 9) == 0:
        return {name: _value(fdp, 1) for name in SAM_PROPERTIES if fdp.ConsumeBool()}
    paths = sorted(set(type_paths(found[1])))
    out: dict[str, Any] = {}
    for _ in range(fdp.ConsumeIntInRange(0, 6) if paths else 0):
        _put(fdp, out, fdp.PickValueInList(paths).lstrip("^").split("."))
    return out


def _put(fdp: atheris.FuzzedDataProvider, place: Any, parts: list[str]) -> None:  # noqa: ANN401
    """Set a value at a path, sometimes stopping short with one of another kind."""
    head, *rest = [p for p in parts if p] or ["A"]
    if head == "*" or not isinstance(place, dict):
        return
    if not rest or fdp.ConsumeIntInRange(0, 5) == 0:
        place[head] = _value(fdp, 1)
    elif rest[0] == "*":
        item: dict[str, Any] = {}
        _put(fdp, item, rest[1:])
        place[head] = [item, _value(fdp, 3)]
    else:
        _put(fdp, place.setdefault(head, {}), rest)


def _template(fdp: atheris.FuzzedDataProvider) -> str:
    resources = {}
    for name in ("A", "B", "C"):
        type_ = fdp.PickValueInList(TYPES)
        resources[name] = {"Type": type_, "Properties": _properties(fdp, type_)}
    return json.dumps(
        {
            "Transform": _value(fdp, 3) if fdp.ConsumeBool() else "AWS::Serverless-2016-10-31",
            "Parameters": {"P": _value(fdp, 3)},
            "Conditions": {"A": _value(fdp, 1)},
            "Mappings": _value(fdp, 2),
            "Globals": _value(fdp, 2),
            "Resources": resources,
            "Outputs": {"A": {"Value": _value(fdp, 2), "Export": {"Name": _value(fdp, 3)}}},
        }
    )


def TestOneInput(data: bytes) -> None:
    """Parse one template, alone or as the only stack of a CDK app."""
    fdp = atheris.FuzzedDataProvider(data)
    app = fdp.ConsumeIntInRange(0, 3) == 0
    built = fdp.ConsumeBool()
    text = _template(fdp) if built else fdp.ConsumeUnicodeNoSurrogates(4096)
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "a.template.json").write_text(text, encoding="utf-8")
        if not app:
            TEMPLATES.parse(root / "a.template.json", ParseOptions()).model_dump_json()
            return
        stack = {"type": "aws:cloudformation:stack", "properties": {}}
        stack["properties"] = {"templateFile": "a.template.json"}
        (root / "manifest.json").write_text(json.dumps({"artifacts": {"a": stack}}))
        APPS.parse(root, ParseOptions()).model_dump_json()


def main() -> None:
    """Run the fuzzer."""
    atheris.Setup(sys.argv, TestOneInput)
    atheris.Fuzz()


if __name__ == "__main__":
    main()
