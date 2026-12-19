"""``stackweight parse``: directories and zips in, a ParsedStack JSON file out."""

import json
import tempfile
import zipfile
from pathlib import Path

import pytest
from typer.testing import CliRunner

from stackweight.cli.app import app
from stackweight.models.parsed_stack import ParsedStack

FIX = Path(__file__).parents[1] / "fixtures" / "stacks" / "terraform"
ANSIBLE = Path(__file__).parents[1] / "fixtures" / "stacks" / "ansible"

MAIN_TF = (
    'provider "aws" {\n  region = "us-east-1"\n}\n'
    'variable "env" {\n  default = "dev"\n}\n'
    'variable "size" {\n  type = number\n  default = 1\n}\n'
    'resource "aws_sqs_queue" "q" {\n'
    '  name = "q-${var.env}-${terraform.workspace}"\n'
    "  delay_seconds = var.size\n}\n"
)


def run(*args: str):
    return CliRunner().invoke(app, ["parse", *args])


def stack_dir(tmp_path: Path) -> Path:
    root = tmp_path / "stack"
    root.mkdir()
    (root / "main.tf").write_text(MAIN_TF)
    return root


def read(out: Path) -> ParsedStack:
    return ParsedStack.model_validate_json(out.read_text())


def test_cli_writes_parsed_stack(tmp_path: Path) -> None:
    out = tmp_path / "out.json"
    r = run(str(FIX / "aws_dating_app"), "--out", str(out))
    assert r.exit_code == 0, r.output
    stack = read(out)
    assert stack.stack_kind == "terraform"
    assert "aws_instance.api[0]" in {res.address for res in stack.resources}
    assert f"wrote {out}" in r.stdout
    assert json.loads(out.read_text())["schema_version"] == "1.0"


def test_cli_accepts_zip(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    archive = tmp_path / "stack.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("infra/main.tf", MAIN_TF)
        zf.writestr("infra/run.sh", "echo hi")
        zf.writestr("infra/inner.zip", b"PK\x03\x04rest")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    out = tmp_path / "out.json"
    r = run(str(archive), "--out", str(out))
    assert r.exit_code == 0, r.output
    stack = read(out)
    queue = stack.resource("aws_sqs_queue.q")
    assert queue.source_ref is not None and queue.source_ref.file == "infra/main.tf"
    assert stack.inventory.files_total == 3 and stack.inventory.files_parsed == 1
    assert [w.message for w in stack.warnings] == ["infra/inner.zip: nested archive not extracted"]
    assert list(scratch.iterdir()) == []  # the extracted tree is removed


def test_cli_cleans_up_when_parsing_fails(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    archive = tmp_path / "empty.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("notes.yml", "a: 1\n")
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    r = run(str(archive), "--out", str(tmp_path / "out.json"))
    assert r.exit_code == 1
    assert "no Terraform or Ansible files found" in r.stderr
    assert list(scratch.iterdir()) == []
    assert not (tmp_path / "out.json").exists()


def test_cli_rejected_archive_exits_1(tmp_path: Path) -> None:
    archive = tmp_path / "evil.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        zf.writestr("../evil.tf", "x")
    r = run(str(archive), "--out", str(tmp_path / "out.json"))
    assert r.exit_code == 1
    assert "archive rejected: path_traversal" in r.stderr


def test_cli_file_that_is_not_a_zip_exits_1(tmp_path: Path) -> None:
    path = tmp_path / "main.tf"
    path.write_text(MAIN_TF)
    r = run(str(path), "--out", str(tmp_path / "out.json"))
    assert r.exit_code == 1
    assert "not a directory or a zip archive" in r.stderr


def test_cli_missing_path_is_usage_error(tmp_path: Path) -> None:
    r = run(str(tmp_path / "nope"), "--out", str(tmp_path / "out.json"))
    assert r.exit_code == 2


def test_cli_requires_out(tmp_path: Path) -> None:
    assert run(str(stack_dir(tmp_path))).exit_code == 2


def test_cli_vars_workspace_and_var_files(tmp_path: Path) -> None:
    root = stack_dir(tmp_path)
    local = tmp_path / "local.tfvars"
    local.write_text('env = "staging"\n')
    (root / "env").mkdir()
    (root / "env" / "prod.tfvars").write_text('env = "prod"\n')
    out = tmp_path / "out.json"
    r = run(str(root), "--var-file", str(local), "--workspace", "blue", "--out", str(out))
    assert r.exit_code == 0, r.output
    assert read(out).resource("aws_sqs_queue.q").attributes["name"].value == "q-staging-blue"
    r = run(str(root), "--var-file", "env/prod.tfvars", "--var", "size=3", "--out", str(out))
    assert r.exit_code == 0, r.output
    queue = read(out).resource("aws_sqs_queue.q")
    assert queue.attributes["name"].value == "q-prod-default"
    assert queue.attributes["delay_seconds"].value == 3
    r = run(str(root), "--var", "env=x", "--var", 'size=["a"]', "--out", str(out))
    assert r.exit_code == 0, r.output
    queue = read(out).resource("aws_sqs_queue.q")
    assert queue.attributes["name"].value == "q-x-default"
    assert queue.attributes["delay_seconds"].is_unknown


def test_cli_var_file_leaving_the_stack_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = stack_dir(tmp_path)
    monkeypatch.chdir(root)
    out = tmp_path / "out.json"
    r = run(str(root), "--var-file", "../../etc/passwd", "--out", str(out))
    assert r.exit_code == 0, r.output
    assert [w.code for w in read(out).warnings] == ["var_file_outside_stack"]


@pytest.mark.parametrize("bad", ["novalue", "=x", 'k={"a":'])
def test_cli_bad_var_is_usage_error(tmp_path: Path, bad: str) -> None:
    r = run(str(stack_dir(tmp_path)), "--var", bad, "--out", str(tmp_path / "out.json"))
    assert r.exit_code == 2


def test_cli_output_directory_must_exist(tmp_path: Path) -> None:
    r = run(str(stack_dir(tmp_path)), "--out", str(tmp_path / "missing" / "out.json"))
    assert r.exit_code == 1
    assert "cannot write" in r.stderr


def test_cli_missing_absolute_var_file_is_usage_error(tmp_path: Path) -> None:
    missing = tmp_path / "missing.tfvars"
    r = run(str(stack_dir(tmp_path)), "--var-file", str(missing), "--out", str(tmp_path / "o"))
    assert r.exit_code == 2


def test_cli_parses_ansible_with_extra_vars(tmp_path: Path) -> None:
    out = tmp_path / "out.json"
    r = run(
        str(ANSIBLE / "aws_dating_app"),
        "--extra-var",
        "environment=dev",
        "--extra-var",
        "media_retention_days=90",
        "--out",
        str(out),
    )
    assert r.exit_code == 0, r.output
    stack = read(out)
    assert stack.stack_kind == "ansible"
    bucket = stack.resource("ansible.site.media_bucket.aws_s3_bucket")
    assert bucket.attributes["bucket"].value == "dating-dev-media"
    assert stack.inventory.config_tasks == 3


def test_cli_parses_mixed_zip(tmp_path: Path) -> None:
    archive = tmp_path / "mixed.zip"
    base = ANSIBLE / "edge_cases" / "mixed"
    with zipfile.ZipFile(archive, "w") as zf:
        for path in sorted(base.rglob("*")):
            if path.is_file() and path.name != "expected.parsed.json":
                zf.write(path, path.relative_to(base).as_posix())
    out = tmp_path / "out.json"
    r = run(str(archive), "--out", str(out))
    assert r.exit_code == 0, r.output
    stack = read(out)
    assert stack.stack_kind == "mixed"
    assert {r.address for r in stack.resources} >= {
        "aws_instance.api",
        "ansible.site.api.aws_instance",
    }
