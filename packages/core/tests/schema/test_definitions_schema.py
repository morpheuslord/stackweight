import json
from pathlib import Path

from typer.testing import CliRunner

from stackweight.cli.app import app
from stackweight.schema.definitions import (
    generate_definitions_schema,
    render_definitions_schema,
)

WEB_SCHEMA = Path(__file__).parents[4] / "apps" / "web" / "lib" / "definitions" / "schema.json"


def test_checked_in_web_schema_is_current() -> None:
    assert WEB_SCHEMA.read_text(encoding="utf-8") == render_definitions_schema(), (
        "run: stackweight schema export-definitions apps/web/lib/definitions/schema.json"
    )


def test_schema_refuses_unknown_fields_and_lists_sections() -> None:
    schema = generate_definitions_schema()
    assert schema["additionalProperties"] is False
    assert {"version", "drivers", "actions", "relations"} <= set(schema["properties"])
    assert schema["required"] == ["version"]
    driver = schema["$defs"]["DriverDef"]
    assert driver["additionalProperties"] is False
    assert driver["properties"]["kind"]["enum"] == ["count", "rate"]


def test_every_key_about_scaling_says_what_it_means() -> None:
    models = generate_definitions_schema()["$defs"]
    for name in ("ScalingDef", "RuleDef", "PlanDef", "WarmPoolDef", "BehaviorDef", "PaceDef",
                 "BalancingDef", "LoadProfileDef", "EventDef"):  # fmt: skip
        model = models[name]
        assert "Attributes:" not in model["description"], name
        silent = [k for k, p in model["properties"].items() if not p.get("description")]
        assert silent == [], name
    pool = models["ScalingDef"]["properties"]["warm_pool"]
    assert pool["description"] == "Instances kept ready beside the group."


def test_cli_exports_definitions_schema(tmp_path) -> None:
    out = tmp_path / "nested" / "schema.json"
    r = CliRunner().invoke(app, ["schema", "export-definitions", str(out)])
    assert r.exit_code == 0, r.output
    assert json.loads(out.read_text(encoding="utf-8")) == generate_definitions_schema()
