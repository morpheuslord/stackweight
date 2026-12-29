"""Secrets are looked for before a commit and a push, with the Gitleaks of CI, never in silence."""

import os
import pathlib
import re
import subprocess

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCAN = ROOT / ".githooks" / "scan-secrets"
FAKE = """#!/bin/sh
[ "$1" = version ] && { echo 8.30.1; exit 0; }
echo "$@" >> "$ASKED"
echo "$SAYS"
exit "$FOUND"
"""


def scan(tmp_path: pathlib.Path, *args: str, found: int = 0, **env: str):
    """Run the script with a stand-in for Gitleaks; return the result and what it was asked."""
    tools = tmp_path / "tools"
    tools.mkdir()
    if found >= 0:
        (tools / "gitleaks").write_text(FAKE)
        (tools / "gitleaks").chmod(0o755)
    for name in ("git", "awk", "cat", "grep"):
        path = subprocess.run(["which", name], capture_output=True, text=True, check=True).stdout
        (tools / name).symlink_to(path.strip())
    asked = tmp_path / "asked"
    asked.write_text("")
    run = subprocess.run(
        ["/bin/sh", str(SCAN), *args],
        cwd=ROOT,
        env={
            "PATH": str(tools),
            "HOME": str(tmp_path),
            "ASKED": str(asked),
            "FOUND": str(found),
            "SAYS": "",
        }
        | env,
        capture_output=True,
        text=True,
        check=False,
    )
    return run, asked.read_text()


def test_every_place_names_the_same_version() -> None:
    ci = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    image = re.search(r"ghcr\.io/gitleaks/gitleaks:v([\d.]+)@sha256:[0-9a-f]{64}", ci)
    assert image is not None
    script = SCAN.read_text(encoding="utf-8")
    assert f'image="{image[0]}"' in script
    assert f"version={image[1]}\n" in script
    hooks = (ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8")
    assert (
        re.search(r"repo: https://github.com/gitleaks/gitleaks\n(?: +#.*\n)* +rev: v(.+)\n", hooks)[
            1
        ]
        == image[1]
    )


def test_the_hooks_can_be_run() -> None:
    for name in ("commit-msg", "pre-commit", "pre-push", "scan-secrets"):
        assert os.access(ROOT / ".githooks" / name, os.X_OK), name


def test_a_finding_stops_and_says_what_to_do(tmp_path: pathlib.Path) -> None:
    run, asked = scan(tmp_path, "staged", found=1)
    assert run.returncode == 1
    assert "--staged --redact" in asked
    assert "STOPPED. This commit has what looks like a secret" in run.stderr
    assert "made_up()" in run.stderr


def test_a_push_scans_every_ref_and_no_deletion(tmp_path: pathlib.Path) -> None:
    refs = f"refs/heads/a aaa refs/heads/a bbb\n(delete) {'0' * 40} refs/heads/b ccc\nx ddd x eee"
    run, asked = scan(tmp_path, "pushed", SCAN_REFS=refs)
    assert run.returncode == 0
    assert "--log-opts=aaa ddd --not --remotes" in asked


def test_deleting_a_branch_scans_nothing(tmp_path: pathlib.Path) -> None:
    run, asked = scan(tmp_path, "pushed", found=1, SCAN_REFS=f"(delete) {'0' * 40} b ccc")
    assert (run.returncode, asked) == (0, "")


def test_a_scan_that_read_nothing_is_no_pass(tmp_path: pathlib.Path) -> None:
    said = '6:19AM ERR error="stderr is not empty"'
    run, _ = scan(tmp_path, "pushed", SCAN_REFS="a aaa a bbb", SAYS=said)
    assert run.returncode == 1
    assert "could not read" in run.stderr


@pytest.mark.parametrize("what", ["staged", "pushed"])
def test_without_gitleaks_it_says_so(tmp_path: pathlib.Path, what: str) -> None:
    run, _ = scan(tmp_path, what, found=-1)
    assert run.returncode == 0
    assert "secret scan: NOT DONE" in run.stderr
