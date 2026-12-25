"""Cut the property names the mapping tests need out of the official CloudFormation schemas.

The registry schemas are published per region as one archive (see
https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/resource-type-schemas.html):

    curl -O https://schema.cloudformation.us-east-1.amazonaws.com/CloudformationSchema.zip
    unzip -q CloudformationSchema.zip -d /tmp/schemas
    uv run python tools/cloudformation_names.py /tmp/schemas

This writes ``packages/core/tests/fixtures/cloudformation/schema_names.json``: for each type a
mapping file names, its settable properties and what kind of value each takes. Properties the
mappings read are followed inwards; the others are only named. No text is copied.
"""

from __future__ import annotations

import datetime
import json
import sys
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from stackweight.parsers.cloudformation.mappings import builtin_mappings
from stackweight.parsers.mapped.build import type_paths

OUTPUT = Path(__file__).parents[1] / "packages/core/tests/fixtures/cloudformation/schema_names.json"
KINDS = {"string": "text", "integer": "whole", "number": "number", "boolean": "bool"}
MAX_DEPTH = 9


def main(folder: Path) -> None:
    """Write the extract from the schemas in ``folder``."""
    schemas = {}
    for path in sorted(folder.glob("*.json")):
        data = json.loads(path.read_text(encoding="utf-8"))
        schemas[data["typeName"]] = data
    mappings = builtin_mappings()
    types: dict[str, Any] = {}
    for name in mappings.types():
        if name not in schemas:
            sys.stderr.write(f"not in the schemas: {name}\n")
            continue
        found = mappings.get(name)
        read = {p.split(".")[0] for p in type_paths(found[1])} if found is not None else set()
        types[name] = _type(schemas[name], read)
    document = {
        "source": "https://schema.cloudformation.us-east-1.amazonaws.com/CloudformationSchema.zip",
        "retrieved": datetime.datetime.now(datetime.UTC).date().isoformat(),
        "types": types,
        "free": sorted(t for t in mappings.free_types() if t in schemas),
    }
    lines = [f" {json.dumps(k)}: {json.dumps(v, separators=(',', ':'))}" for k, v in types.items()]
    head = json.dumps({k: v for k, v in document.items() if k != "types"}, indent=1)[:-2]
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(f'{head},\n "types": {{\n' + ",\n".join(lines) + "\n }\n}\n")


def _type(schema: Mapping[str, Any], read: set[str]) -> dict[str, Any]:
    given_by_aws = {
        p.removeprefix("/properties/")
        for p in schema.get("readOnlyProperties", [])
        if p.count("/") == 2
    }
    return {
        name: _shape(body, schema, 0 if name in read else MAX_DEPTH, ())
        for name, body in sorted(schema["properties"].items())
        if name not in given_by_aws
    }


def _shape(
    body: Mapping[str, Any], schema: Mapping[str, Any], depth: int, seen: tuple[str, ...]
) -> Any:  # noqa: ANN401
    """Return a kind, a map of names for an object, or a list of one shape for an array."""
    reference = body.get("$ref")
    if isinstance(reference, str):
        if reference in seen:
            return "object"
        target: Any = schema
        for part in reference.removeprefix("#/").split("/"):
            target = target[part]
        return _shape(target, schema, depth, (*seen, reference))
    options = [o for key in ("oneOf", "anyOf", "allOf") for o in body.get(key, [])]
    kind = body.get("type")
    if isinstance(kind, list):
        kind = next((k for k in kind if k != "object"), kind[0])
    if kind in KINDS:
        return KINDS[kind]
    if kind == "array" or "items" in body:
        items = body.get("items", {})
        return [_shape(items, schema, depth + 1, seen)] if depth < MAX_DEPTH else "list"
    names = dict(body.get("properties", {}))
    for option in options:
        inner = option.get("properties")
        names.update(inner if isinstance(inner, Mapping) else {})
    if names and depth < MAX_DEPTH:
        return {n: _shape(b, schema, depth + 1, seen) for n, b in sorted(names.items())}
    if not names and options and depth < MAX_DEPTH:
        shapes = [_shape(o, schema, depth, seen) for o in options]
        merged: dict[str, Any] = {}
        for shape in shapes:
            merged.update(shape if isinstance(shape, dict) else {})
        return merged or shapes[0]
    return "object"


if __name__ == "__main__":
    main(Path(sys.argv[1]))
