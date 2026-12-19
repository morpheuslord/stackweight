import json
from pathlib import Path

import yaml
from typer.testing import CliRunner

from stackweight.cli.app import app

REF = "https://aws.amazon.com/vpc/pricing/"
MODEL = {
    "type": "aws_eip",
    "provider": "aws",
    "references": [REF],
    "components": [
        {
            "id": "hours",
            "unit": "hour",
            "quantity": "730",
            "price": {"service": "AmazonVPC", "filters": {"group": "x"}},
        }
    ],
}


def catalog_dir(tmp_path: Path, model: dict) -> Path:
    root = tmp_path / "cat"
    (root / "aws" / "costmodels").mkdir(parents=True)
    (root / "aws" / "costmodels" / "aws_eip.yaml").write_text(
        yaml.safe_dump(model), encoding="utf-8"
    )
    return root


def test_validate_ok(tmp_path):
    r = CliRunner().invoke(app, ["catalog", "validate", "--dir", str(catalog_dir(tmp_path, MODEL))])
    assert r.exit_code == 0, r.output
    assert "catalog is valid: 1 cost models, 0 free types, 0 hidden-cost rules" in r.stdout


def test_validate_reports_problems(tmp_path):
    bad = json.loads(json.dumps(MODEL))
    bad["components"][0]["quantity"] = "attrs.("
    r = CliRunner().invoke(app, ["catalog", "validate", "--dir", str(catalog_dir(tmp_path, bad))])
    assert r.exit_code == 1
    assert "aws/costmodels/aws_eip.yaml: aws_eip component hours quantity: syntax error" in r.stderr
    assert "1 problem(s) found" in r.stderr


def test_validate_missing_dir(tmp_path):
    r = CliRunner().invoke(app, ["catalog", "validate", "--dir", str(tmp_path / "none")])
    assert r.exit_code == 1
    assert "catalog directory not found" in r.stderr


def test_coverage_to_stdout_and_file(tmp_path):
    root = catalog_dir(tmp_path, MODEL)
    r = CliRunner().invoke(app, ["catalog", "coverage", "--dir", str(root)])
    assert r.exit_code == 0, r.output
    assert r.stdout.startswith("# Catalog coverage")
    out = tmp_path / "coverage.md"
    schema = tmp_path / "s.json"
    schema.write_text(
        json.dumps({"provider_schemas": {"aws": {"resource_schemas": {"aws_mq_broker": {}}}}})
    )
    args = [
        "catalog",
        "coverage",
        "--dir",
        str(root),
        "--out",
        str(out),
        "--provider-schema",
        str(schema),
        "--provider-version",
        "aws=6.1.0",
    ]
    r = CliRunner().invoke(app, args)
    assert r.exit_code == 0, r.output
    assert "### AWS (6.1.0): 1 types not covered" in out.read_text()


def test_coverage_rejects_bad_inputs(tmp_path):
    root = catalog_dir(tmp_path, MODEL)
    r = CliRunner().invoke(
        app, ["catalog", "coverage", "--dir", str(root), "--provider-version", "aws"]
    )
    assert r.exit_code == 2
    bad = tmp_path / "bad.json"
    bad.write_text("{}")
    r = CliRunner().invoke(
        app, ["catalog", "coverage", "--dir", str(root), "--provider-schema", str(bad)]
    )
    assert r.exit_code == 1
    assert "not a provider schema" in r.stderr
