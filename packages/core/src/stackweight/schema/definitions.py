"""Generate the JSON Schema of a definition file (``DefinitionDoc``).

The web app's script editor validates YAML against this schema as you type. The checked-in
copy lives at ``apps/web/lib/definitions/schema.json``; a test compares it with
:func:`generate_definitions_schema`, and ``stackweight schema export-definitions`` rewrites it.

The schema checks shape only, like the models it comes from. Cross-field checks (driver
references, operation names, units) stay with the server's validation.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from stackweight.load.schema import DefinitionDoc

DEFINITIONS_SCHEMA_ID = (
    "https://github.com/morpheuslord/stackweight/schemas/definitions.schema.json"
)


def generate_definitions_schema() -> dict[str, Any]:
    """Return the JSON Schema (draft 2020-12) describing a definition file."""
    schema = DefinitionDoc.model_json_schema(by_alias=True, mode="validation")
    schema["$schema"] = "https://json-schema.org/draft/2020-12/schema"
    schema["$id"] = DEFINITIONS_SCHEMA_ID
    schema["title"] = "Stackweight definitions"
    schema["description"] = (
        "Drivers, actions and relations of a Stackweight definition set, version 1."
    )
    return schema


def render_definitions_schema() -> str:
    """Return the schema as stable, indented JSON text ending with a newline."""
    return json.dumps(generate_definitions_schema(), indent=2, sort_keys=True) + "\n"


def write_definitions_schema(path: Path) -> None:
    """Write the schema to ``path``, creating parent directories as needed."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_definitions_schema(), encoding="utf-8")
