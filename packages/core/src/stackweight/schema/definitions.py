"""Generate the JSON Schema of a definition file (``DefinitionDoc``).

The web app's script editor validates YAML against this schema as you type. The checked-in
copy lives at ``apps/web/lib/definitions/schema.json``; a test compares it with
:func:`generate_definitions_schema`, and ``stackweight schema export-definitions`` rewrites it.

The schema checks shape only, like the models it comes from. Cross-field checks (driver
references, operation names, units) stay with the server's validation.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any, Final

from stackweight.load.schema import DefinitionDoc

DEFINITIONS_SCHEMA_ID = (
    "https://github.com/morpheuslord/stackweight/schemas/definitions.schema.json"
)
_HEADING: Final = "\n\nAttributes:\n"
_SETTING: Final = re.compile(r"^ {4}(\w+): (.*(?:\n(?: {5,}.*)?)*)", re.MULTILINE)

_SAME_KEYS: Final = {"LoadProfileDef": "ShapeDef"}
"""Models that have every key of another one, which says what they mean."""


def _plain(text: str) -> str:
    """Return a docstring's text on one line, with its code marked as Markdown marks it."""
    return re.sub(r"\s+", " ", text).strip().replace("``", "`")


def _with_help(model: dict[str, Any]) -> None:
    """Move what a model's docstring says of each key to that key, where an editor shows it."""
    about, found, keys = str(model.get("description", "")).partition(_HEADING)
    if not about:
        return
    model["description"] = _plain(about)
    if not found:
        return
    properties = model.get("properties", {})
    for name, text in _SETTING.findall(keys):
        key = properties.get(name) or properties.get(name.rstrip("_"))
        if key is not None and "description" not in key:
            key["description"] = _plain(text)


def generate_definitions_schema() -> dict[str, Any]:
    """Return the JSON Schema (draft 2020-12) describing a definition file."""
    schema = DefinitionDoc.model_json_schema(by_alias=True, mode="validation")
    for model in schema["$defs"].values():
        _with_help(model)
    for name, other in _SAME_KEYS.items():
        for key, about in schema["$defs"][other]["properties"].items():
            schema["$defs"][name]["properties"][key].setdefault(
                "description", about.get("description", "")
            )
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
