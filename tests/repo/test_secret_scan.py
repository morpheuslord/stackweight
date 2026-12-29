"""Secrets are looked for before a commit and a push, with the Gitleaks of CI, never in silence."""

import os
import pathlib
import re
import subprocess

import pytest
from support.made_up import made_up

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCAN = ROOT / ".githooks" / "scan-secrets"
FAKE = """#!/bin/sh
[ "$1" = version ] && { echo 8.30.1; exit 0; }
echo "$@" >> "$ASKED"
echo "$SAYS"
case "$2" in --log-opts=*)
    # What Gitleaks does with them; see NewGitLogCmd in its sources/git.go.
    if git log -p -U0 ${2#--log-opts=} | grep -q "$LOOK_FOR"; then exit 1; fi ;;
esac
exit "$FOUND"
"""


def scan(tmp_path: pathlib.Path, *args: str, found: int = 0, repo: pathlib.Path = ROOT, **env: str):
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
        cwd=repo,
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
    script = SCAN.read_text(encoding="utf-8")
    image = re.search(r'image="ghcr\.io/gitleaks/gitleaks:v([\d.]+)@sha256:[0-9a-f]{64}"', script)
    assert image is not None
    assert f"version={image[1]}\n" in script
    ci = (ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8")
    assert "run: .githooks/scan-secrets history\n" in ci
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


def test_a_token_on_another_branch_fails_only_that_branch(tmp_path: pathlib.Path) -> None:
    repo = tmp_path / "repo"
    repo.mkdir()
    token = made_up("swk_")

    def git(*args: str) -> None:
        who = ["-c", "user.name=t", "-c", "user.email=t@example.com", "-c", "commit.gpgsign=false"]
        subprocess.run(["git", *who, *args], cwd=repo, check=True, capture_output=True)

    git("init", "-b", "main")
    git("commit", "--allow-empty", "-m", "start")
    git("checkout", "-b", "other")
    (repo / "a.py").write_text(token)
    git("add", ".")
    git("commit", "-m", "leak")
    git("rm", "a.py")
    git("commit", "-m", "take it out again")
    git("checkout", "main")
    git("commit", "--allow-empty", "-m", "go on")
    (tmp_path / "one").mkdir()
    run, _ = scan(tmp_path / "one", "history", repo=repo, LOOK_FOR=token)
    assert run.returncode == 0, run.stderr
    git("merge", "--no-ff", "other", "-m", "merge")
    (tmp_path / "two").mkdir()
    run, _ = scan(tmp_path / "two", "history", repo=repo, LOOK_FOR=token)
    assert run.returncode == 1
    assert "The history of this commit has what looks like a secret" in run.stderr


def test_ci_does_not_pass_without_gitleaks(tmp_path: pathlib.Path) -> None:
    run, _ = scan(tmp_path, "history", found=-1)
    assert run.returncode == 1


@pytest.mark.parametrize("what", ["staged", "pushed"])
def test_without_gitleaks_it_says_so(tmp_path: pathlib.Path, what: str) -> None:
    run, _ = scan(tmp_path, what, found=-1)
    assert run.returncode == 0
    assert "secret scan: NOT DONE" in run.stderr
