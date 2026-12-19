"""Generate and write the JSON Schema of ``ParsedStack``.

The checked-in copy at ``parsed_stack.schema.json`` must match :func:`generate_schema`; a test
and the ``schema-check`` CI job enforce it.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from stackweight.models.parsed_stack import SCHEMA_VERSION, ParsedStack

SCHEMA_PATH = Path(__file__).with_name("parsed_stack.schema.json")
SCHEMA_ID = "https://github.com/morpheuslord/stackweight/schemas/parsed_stack.schema.json"


def generate_schema() -> dict[str, Any]:
    """Return the JSON Schema (draft 2020-12) describing a serialised ``ParsedStack``."""
    schema = ParsedStack.model_json_schema(by_alias=True)
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["$id"] = SCHEMA_ID
    schema["description"] = f"Stackweight ParsedStack, schema version {SCHEMA_VERSION}."
    return schema


def render_schema() -> str:
    """Return the schema as stable, indented JSON text ending with a newline."""
    return json.dumps(generate_schema(), indent=2, sort_keys=True) + "\n"


def write_schema(path: Path) -> None:
    """Write the schema to ``path``, creating parent directories as needed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_schema(), encoding="utf-8")
