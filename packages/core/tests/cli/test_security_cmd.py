"""``stackweight security``: reading cloudg's folder, running cloudg, and refusing politely."""

from __future__ import annotations

import json
import shutil
import sys
import uuid
from pathlib import Path

import httpx
import pytest
from support.running import SHOP, asset, write
from typer.testing import CliRunner

from stackweight.cli.app import app
from stackweight.repo.remote import Remote
from stackweight.security import LiveCloud, read_cloudg
from stackweight.security.running import Scope, command

STACK, CHANGED = str(SHOP), str(SHOP / "changed")


def run(*args: str, code: int = 0) -> str:
    result = CliRunner().invoke(app, ["security", *args])
    assert result.exit_code == code, result.output
    return result.output


def test_the_table_says_what_is_open_and_what_differs() -> None:
    text = run(STACK, "--cloud", CHANGED, "--all")
    assert "19 of 20 resources found running, 4 open to the internet, 4 to fix now" in text
    lines = text.splitlines()
    assert "  aws_db_instance.main  port 5432       closed in the code" in lines
    assert not any(line.startswith("  aws_lb.public  ") for line in lines)  # nothing answers on 80
    assert "Ways an attacker could take, the most likely first:" in lines
    assert "the internet > aws_security_group.db > aws_db_instance.main" in text
    assert "critical  aws_db_instance.main: Sensitive ports reachable" in text


def test_a_cloud_that_is_as_the_code_says() -> None:
    text = run(STACK, "--cloud", str(SHOP / "clean"), "--all", "--fail-on", "look")
    assert "Different from the code: nothing" in text
    assert "aws_lb.public  port 443        as in the code" in text
    assert "Findings on this code's resources: none" in text
    assert "Ways an attacker could take: none found" in text


def test_it_can_fail_a_build() -> None:
    run(STACK, "--cloud", CHANGED, "--fail-on", "now", code=1)
    run(STACK, "--cloud", CHANGED)


def test_what_is_saved_gives_the_same_map(tmp_path: Path) -> None:
    saved, first, second = (tmp_path / n for n in ("cloud.json", "a.json", "b.json"))
    state = ("--state", str(SHOP / "state.json"))
    run(
        STACK,
        "--cloud",
        CHANGED,
        *state,
        "--save",
        str(saved),
        "--format",
        "json",
        "--out",
        str(first),
    )
    run(STACK, "--cloud", str(saved), "--format", "json", "--out", str(second))
    assert first.read_text() == second.read_text()
    assert json.loads(first.read_text())["counts"]["differences"] == 12
    text = saved.read_text()
    assert "kept-in-the-state-only" not in text
    assert "DB_PASSWORD" not in text


def test_push_sends_what_save_writes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    folder = Path(shutil.copytree(SHOP, tmp_path / "shop"))
    text = run(str(folder), "--cloud", CHANGED, "--push", code=2)
    assert "there is no Stackweight project" in text
    (folder / ".stackweight").mkdir()
    (folder / ".stackweight" / "project").write_text(
        f'name = "shop"\nserver = "https://sw.example.com"\nproject_id = "{uuid.uuid4()}"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("STACKWEIGHT_AGENT_KEY", "swk_abc_" + "k" * 40)
    monkeypatch.setenv("STACKWEIGHT_AGENT_URL", "https://sw.example.com")
    sent: list[httpx.Request] = []

    def answer(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return httpx.Response(status, json={"code": "security_map_off", "detail": "It is off."})

    transport = httpx.MockTransport(answer)
    of = Remote.of
    monkeypatch.setattr(Remote, "of", lambda project, key: of(project, key, transport=transport))
    status = 200
    text = run(str(folder), "--cloud", CHANGED, "--push")
    assert "4 to fix now" in text
    assert "Sent to https://sw.example.com." in text
    assert (sent[0].method, sent[0].url.path.rsplit("/", 1)[1]) == ("PUT", "live-cloud")
    assert LiveCloud.unpacked(sent[0].content) == read_cloudg(SHOP / "changed")
    assert not sent[0].url.query
    (folder / "prod.tfvars").write_text("", encoding="utf-8")
    run(str(folder), "--cloud", CHANGED, "--push", "--env", "prod")
    assert sent[1].url.params["environment"] == "prod"
    status = 409
    assert "It is off." in run(str(folder), "--cloud", CHANGED, "--push", code=3)


def test_without_a_cloud_it_says_that_the_step_is_optional() -> None:
    text = run(STACK, code=2)
    assert "This step is optional" in text
    assert "cloudg" in text


@pytest.mark.parametrize(
    ("args", "code", "said"),
    [
        (["--cloud", "/nowhere"], 1, "there is no /nowhere"),
        (["--cloud", CHANGED, "--profile", "x"], 2, "are for --run"),
        (["--cloud", CHANGED, "--regions", "all"], 2, "are for --run"),
        (["--cloud", CHANGED, "--state", str(SHOP / "main.tf")], 1, "can't be read as a Terraform"),
        (
            ["--cloud", CHANGED, "--state", f"{CHANGED}/paths-findings.json"],
            1,
            "is not a Terraform",
        ),
    ],
)
def test_what_cannot_be_read_is_an_error(args: list[str], code: int, said: str) -> None:
    assert said in run(STACK, *args, code=code)


def test_a_saved_file_of_a_newer_format_is_refused(tmp_path: Path) -> None:
    file = tmp_path / "cloud.json"
    file.write_text('{"format": 2, "read_at": "2026-12-28T00:00:00Z"}', encoding="utf-8")
    assert "format is wrong" in run(STACK, "--cloud", str(file), code=1)


def test_unsure_resources_and_gaps_are_listed(tmp_path: Path) -> None:
    folder = write(
        tmp_path / "cloud",
        [asset("aws", "arn:aws:s3:::other", "other")],
        steps={"aws": {"sqs": "FAILED"}},
    )
    text = run(STACK, "--cloud", str(folder))
    assert "aws_sqs_queue.orders: cloudg could not read all resources of this kind" in text
    assert "cloudg could not read everything in 123456789012: sqs." in text
    assert "Open to the internet: nothing in this code" in text


# -- running cloudg -----------------------------------------------------------------------------


def fake(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, body: str) -> None:
    folder = tmp_path / "bin"
    folder.mkdir()
    program = folder / "cloudg"
    program.write_text(f"#!{sys.executable}\nimport shutil, sys\n{body}", encoding="utf-8")
    program.chmod(0o755)
    monkeypatch.setenv("PATH", str(folder))


COPY = f"""
out = sys.argv[sys.argv.index("-o") + 1]
print("reading", *sys.argv[3:])
shutil.copytree({CHANGED!r}, out, dirs_exist_ok=True)
"""


@pytest.mark.skipif(sys.platform == "win32", reason="the stand-in is a script")
def test_it_has_cloudg_read_the_regions_of_the_code(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake(tmp_path, monkeypatch, COPY)
    kept = tmp_path / "kept"
    text = run(STACK, "--run", "--cloud", str(kept))
    assert "4 to fix now" in text
    assert (kept / "inventory-map.json").is_file()
    assert "4 to fix now" in run(STACK, "--run", "--regions", "eu-west-1, eu-west-2")


@pytest.mark.skipif(sys.platform == "win32", reason="the stand-in is a script")
def test_a_cloudg_that_fails_is_an_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake(tmp_path, monkeypatch, "sys.exit(3)")
    assert "cloudg ended with status 3" in run(STACK, "--run", code=1)


def test_without_cloudg_it_says_how_to_install_it(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("PATH", "")
    assert 'pipx install "cloudg[all]"' in run(STACK, "--run", code=1)


def test_code_that_is_in_no_cloud_is_not_read(tmp_path: Path) -> None:
    (tmp_path / "web.yaml").write_text(
        "apiVersion: v1\nkind: Service\nmetadata: {name: web}\nspec: {ports: [{port: 80}]}\n",
        encoding="utf-8",
    )
    assert "nothing in this code is on AWS" in run(str(tmp_path), "--run", code=1)


def test_the_command_is_a_list_of_plain_arguments() -> None:
    scope = Scope(("aws", "gcp"), ("eu-west-1",), clusters=True, account=("--profile", "a b; rm"))
    line = command("cloudg", scope, Path("c.yaml"), Path("out"))
    assert line[:9] == ["cloudg", "-c", "c.yaml", "map", "-p", "aws", "-p", "gcp", "--regions"]
    assert "a b; rm" in line
    assert "--no-kubernetes" not in line
    assert "--no-kubernetes" in command("cloudg", Scope(("aws",)), Path("c"), Path("o"))
