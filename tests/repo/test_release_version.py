import importlib.util
import pathlib
import subprocess
import sys

import pytest

SCRIPT = pathlib.Path(__file__).resolve().parents[2] / "tools" / "ci" / "release_version.py"
_spec = importlib.util.spec_from_file_location("release_version", SCRIPT)
assert _spec is not None and _spec.loader is not None
release_version = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(release_version)


@pytest.mark.parametrize(
    ("tag", "version", "prerelease"),
    [
        ("v1.0.0-dev-1", "1.0.0.dev1", True),
        ("v1.0.0.dev1", "1.0.0.dev1", True),
        ("v0.0.1a1", "0.0.1a1", True),
        ("v1.2.0rc2", "1.2.0rc2", True),
        ("v1.2.0", "1.2.0", False),
    ],
)
def test_matching_tags(tag: str, version: str, prerelease: bool) -> None:
    assert release_version.check(tag, version) == (version, prerelease)


@pytest.mark.parametrize(
    ("tag", "message"),
    [("v1.0.0-dev-1", "stackweight.__version__ is 0.0.1a1"), ("vnot-a-version", "not a PEP 440")],
)
def test_mismatches_are_explained(tag: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        release_version.check(tag, "0.0.1a1")


def test_script_prints_github_outputs() -> None:
    from stackweight import __version__

    done = subprocess.run(
        [sys.executable, "-I", str(SCRIPT), f"v{__version__}"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    assert done.stdout.splitlines()[0] == f"version={__version__}"
    wrong = subprocess.run(
        [sys.executable, "-I", str(SCRIPT), "v9.9.9"], check=False, capture_output=True, text=True
    )
    assert wrong.returncode == 1
    assert "v9.9.9" in wrong.stderr
