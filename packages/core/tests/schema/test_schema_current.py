import json

from typer.testing import CliRunner

from stackweight.cli.app import app
from stackweight.schema.export import SCHEMA_PATH, generate_schema


def test_checked_in_schema_is_current() -> None:
    assert json.loads(SCHEMA_PATH.read_text(encoding="utf-8")) == generate_schema()


def test_schema_names_edge_aliases() -> None:
    edge = generate_schema()["$defs"]["Edge"]
    assert {"from", "to"} <= set(edge["properties"])


def test_cli_schema_export(tmp_path) -> None:
    out = tmp_path / "schema.json"
    r = CliRunner().invoke(app, ["schema", "export", str(out)])
    assert r.exit_code == 0, r.output
    assert json.loads(out.read_text(encoding="utf-8")) == generate_schema()
