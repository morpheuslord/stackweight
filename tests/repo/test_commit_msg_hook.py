import pathlib
import subprocess

HOOK = pathlib.Path(__file__).resolve().parents[2] / ".githooks" / "commit-msg"


def run(msg: str, tmp_path: pathlib.Path) -> int:
    f = tmp_path / "MSG"
    f.write_text(msg)
    return subprocess.run(["sh", str(HOOK), str(f)], check=False, capture_output=True).returncode


def test_rejects_coauthor(tmp_path: pathlib.Path) -> None:
    assert run("feat: x\n\nCo-Authored-By: someone <a@b>", tmp_path) != 0


def test_rejects_generated_with(tmp_path: pathlib.Path) -> None:
    assert run("feat: x\n\nGenerated with some tool", tmp_path) != 0


def test_rejects_anthropic_noreply(tmp_path: pathlib.Path) -> None:
    assert run("feat: x\n\nby <noreply@anthropic.com>", tmp_path) != 0


def test_rejects_non_conventional(tmp_path: pathlib.Path) -> None:
    assert run("did stuff", tmp_path) != 0


def test_accepts_clean_conventional(tmp_path: pathlib.Path) -> None:
    assert run("feat(core): add value model", tmp_path) == 0


def test_ignores_comment_lines(tmp_path: pathlib.Path) -> None:
    assert run("fix: handle empty zip\n# Please enter the commit message\n", tmp_path) == 0
