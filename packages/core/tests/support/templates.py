"""Write small CloudFormation stacks to disk and parse them."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from textwrap import dedent
from typing import Any

import yaml

from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.resource import Resource
from stackweight.models.values import AttrValue
from stackweight.parsers.base import ParseOptions
from stackweight.parsers.cloudformation.evaluator import Evaluator
from stackweight.parsers.cloudformation.loader import parse_template
from stackweight.parsers.cloudformation.values import NO_VALUE, deployed, unknown
from stackweight.parsers.registry import StackParser


def write(root: Path, files: Mapping[str, str]) -> Path:
    """Write ``files`` (path to text) below ``root``."""
    for name, text in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(dedent(text), encoding="utf-8")
    return root


def parse(root: Path, files: Mapping[str, str] | str, **options: Any) -> ParsedStack:
    """Parse a stack of ``files``, or of one ``template.yaml``, in ap-south-1 unless told."""
    write(root, {"template.yaml": files} if isinstance(files, str) else files)
    given = options.pop("variables", {"AWS::Region": "ap-south-1"})
    clock = datetime(2026, 1, 1, tzinfo=UTC)
    parser = StackParser(clock=lambda: clock)
    return parser.parse(root, ParseOptions(var_overrides=given, **options))


def by_address(stack: ParsedStack) -> dict[str, Resource]:
    """Return resources by address, without the leading ``cloudformation.`` or ``cdk.``."""
    return {r.address.partition(".")[2]: r for r in stack.resources}


def types(stack: ParsedStack) -> list[str]:
    """Return the sorted type of every resource."""
    return sorted(r.type for r in stack.resources)


def codes(stack: ParsedStack) -> list[str]:
    """Return the sorted codes of the warnings."""
    return sorted(w.code for w in stack.warnings)


def value(resource: Resource, name: str) -> Any:
    """Return a known attribute's value."""
    attribute = resource.attributes[name]
    assert not attribute.is_unknown, f"{name}: {attribute.reason}"
    return attribute.value


def attribute(resource: Resource, name: str) -> AttrValue:
    """Return an attribute."""
    return resource.attributes[name]


class FakeNames:
    """Names of a stack in ap-south-1 with two parameters and one bucket."""

    region = "ap-south-1"

    def ref(self, name: str) -> Any:
        """Give parameters, the region and the bucket."""
        known: dict[str, Any] = {
            "Env": "prod",
            "Subnets": ["a", "b"],
            "AWS::Region": self.region,
            "Count": 3,
        }
        if name == "AWS::NoValue":
            return NO_VALUE
        if name in known:
            return known[name]
        if name == "Bucket":
            return deployed("Bucket", "${aws_s3_bucket.Bucket.id}")
        return unknown(f"{name} is not there")

    def get_att(self, name: str, attribute: str) -> Any:
        """Give any attribute of any resource, known after apply."""
        return deployed(name, f"${{{name}.{attribute}}}")

    def import_value(self, name: Any) -> Any:
        """Give the name back."""
        return f"imported {name}"

    def stack_output(self, stack: Any, output: Any) -> Any:
        """Give the names back."""
        return f"{stack}/{output}"

    def include(self, location: Any) -> Any:
        """Give a fragment with one entry."""
        return {"Included": str(location)}


def evaluator(mappings: str = "{}", conditions: str = "{}") -> Evaluator:
    """Return an evaluator over :class:`FakeNames` with YAML mappings and conditions."""
    template = f"Resources: {{}}\nMappings: {mappings}\nConditions: {conditions}\n"
    document, _ = parse_template(template)
    return Evaluator(FakeNames(), document["Mappings"], document["Conditions"])


def node(text: str) -> Any:
    """Read one YAML value with CloudFormation's tags."""
    document, _ = parse_template(f"Resources: {{}}\nMetadata: {{Value: {text}}}\n")
    return document["Metadata"]["Value"]


def as_yaml(data: Any) -> str:
    """Write plain data as YAML."""
    return str(yaml.safe_dump(data, sort_keys=False))
