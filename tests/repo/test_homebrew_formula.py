import pathlib
import re
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "tools" / "ci" / "homebrew_formula.py"
WORKFLOWS = ROOT / ".github" / "workflows"
URL = "https://github.com/morpheuslord/stackweight/releases/download/v1.2.0"
ARM = "stackweight-agent-macos-arm64"
INTEL = "stackweight-agent-macos-x86_64"
SUMS = f"{'a' * 64}  {ARM}\n{'b' * 64} *{INTEL}\n{'c' * 64}  stackweight-1.2.0.tar.gz\n"


def run(tmp_path: pathlib.Path, sums: str, url: str = URL) -> subprocess.CompletedProcess[str]:
    path = tmp_path / "SHA256SUMS"
    path.write_text(sums, encoding="utf-8")
    return subprocess.run(
        [sys.executable, "-I", str(SCRIPT), str(path), url],
        check=False,
        capture_output=True,
        text=True,
    )


def test_each_chip_gets_its_own_file_and_checksum(tmp_path: pathlib.Path) -> None:
    result = run(tmp_path, SUMS)
    assert result.returncode == 0, result.stderr
    names = re.search(r'executable = on_arch_conditional arm: "(.+)", intel: "(.+)"', result.stdout)
    digests = re.search(r'arm: +"([0-9a-f]+)",\n +intel: "([0-9a-f]+)"', result.stdout)
    assert names is not None
    assert digests is not None
    assert names.groups() == (ARM, INTEL)
    assert digests.groups() == ("a" * 64, "b" * 64)
    assert f'url "{URL}/#{{executable}}"' in result.stdout


def test_only_a_pre_release_names_its_version(tmp_path: pathlib.Path) -> None:
    assert "\n  version " not in run(tmp_path, SUMS).stdout
    text = run(tmp_path, SUMS, URL + ".dev1").stdout
    assert f'url "{URL}.dev1/#{{executable}}"\n  version "1.2.0.dev1"\n  sha256' in text


def test_no_placeholder_is_left(tmp_path: pathlib.Path) -> None:
    text = run(tmp_path, SUMS).stdout
    assert "{{" not in text
    assert "_digest" not in text
    assert '"stackweight #{version}"' in text


def test_a_release_without_a_macos_file_is_refused(tmp_path: pathlib.Path) -> None:
    result = run(tmp_path, SUMS.replace(INTEL, "something-else"))
    assert result.returncode == 1
    assert INTEL in result.stderr
    assert result.stdout == ""


def test_an_address_that_is_not_a_tag_is_refused(tmp_path: pathlib.Path) -> None:
    for url in ("https://example.com/latest", 'https://example.com/"/v1.0.0', "ftp://x/v1.0.0"):
        assert run(tmp_path, SUMS, url).returncode == 1


def test_the_workflows_build_and_expect_the_files_the_formula_names() -> None:
    build = (WORKFLOWS / "agent-build.yml").read_text(encoding="utf-8")
    release = (WORKFLOWS / "release.yml").read_text(encoding="utf-8")
    for asset in (ARM, INTEL):
        assert asset.removeprefix("stackweight-agent-") in build
        assert asset in release
    assert "tools/ci/homebrew_formula.py" in release
