"""Run small Azure templates in tests."""

from __future__ import annotations

import json
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.resource import Resource
from stackweight.parsers.azure.arm.reader import read_json
from stackweight.parsers.azure.arm.template import read_template
from stackweight.parsers.azure.bicep.template import read_bicep
from stackweight.parsers.azure.blanks import Blank
from stackweight.parsers.azure.deployment import Deployment
from stackweight.parsers.azure.engine import Engine
from stackweight.parsers.azure.evaluator import Dynamic
from stackweight.parsers.azure.files import StackFiles
from stackweight.parsers.azure.parser import ArmParser, BicepParser
from stackweight.parsers.azure.template import DeploymentTemplate
from stackweight.parsers.base import ParseOptions

CLOCK = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
SCHEMA = "https://schema.management.azure.com/schemas/2019-04-01/deploymentTemplate.json#"


@dataclass(frozen=True)
class Unknown:
    """An unknown output: what is shown for it, why it is unknown and what it is read from."""

    text: str
    reasons: tuple[str, ...]
    refs: tuple[tuple[str, str], ...] = ()


def write(directory: Path, files: Mapping[str, str | dict[str, Any]]) -> Path:
    """Write files, dictionaries as JSON, and return the directory."""
    for name, content in files.items():
        path = directory / name
        path.parent.mkdir(parents=True, exist_ok=True)
        text = content if isinstance(content, str) else json.dumps(content, indent=2)
        path.write_text(text, encoding="utf-8")
    return directory


def arm(resources: list[Any] | dict[str, Any], **sections: Any) -> dict[str, Any]:
    """Return an ARM template with these resources and other top-level sections."""
    return {
        "$schema": SCHEMA,
        "contentVersion": "1.0.0.0",
        **{k.replace("_", "-") if k == "content_version" else k: v for k, v in sections.items()},
        "resources": resources,
    }


def parse(directory: Path, root: str, options: ParseOptions | None = None) -> ParsedStack:
    """Parse one root file with the fixed clock."""
    parser = (BicepParser if root.endswith(".bicep") else ArmParser)(clock=lambda: CLOCK)
    given = options or ParseOptions()
    return parser.parse_root_with_files(directory / root, directory, given).stack


def by_address(stack: ParsedStack) -> dict[str, Resource]:
    """Return the resources of a stack by address."""
    return {r.address: r for r in stack.resources}


def only(stack: ParsedStack, type_: str) -> Resource:
    """Return the one resource of a type."""
    found = [r for r in stack.resources if r.type == type_]
    assert len(found) == 1, [r.address for r in stack.resources]
    return found[0]


def outputs(directory: Path, root: str) -> dict[str, Any]:
    """Return every output of a template, with unknown ones as :class:`Unknown`."""
    files = StackFiles(directory)
    templates: dict[str, DeploymentTemplate] = {}

    def load(path: str) -> DeploymentTemplate:
        if path not in templates:
            text = files.text(path)
            if path.endswith(".bicep"):
                templates[path] = read_bicep(text, path, files.warn)
            else:
                templates[path] = read_template(read_json(text), path)
        return templates[path]

    engine = Engine(files, CLOCK, load, {})
    template = load(root)
    place = engine.root_place.at(template.scope)
    deployment = Deployment(engine, template, place, root_values={})
    found = {name: _plain(engine, deployment.output(name)) for name in template.outputs}
    assert not files.warnings, files.warnings
    return found


def _plain(engine: Engine, value: Any) -> Any:
    if isinstance(value, Dynamic):
        value = value.plain()
    if isinstance(value, Blank):
        if value.identity:
            return value.text
        return Unknown(value.text, tuple(sorted(value.reasons)), tuple(sorted(value.refs)))
    if isinstance(value, Mapping):
        return {k: _plain(engine, v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(engine, v) for v in value]
    return engine.blanks.show(value) if isinstance(value, str) else value
