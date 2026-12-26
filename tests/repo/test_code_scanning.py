"""Findings of the code scan are caught before a merge."""

import configparser
import pathlib
import re

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]


def test_pylint_skips_the_paths_that_codacy_skips() -> None:
    settings = configparser.ConfigParser()
    settings.read(ROOT / ".pylintrc", encoding="utf-8")
    ours = [re.compile(p.strip()) for p in settings["MAIN"]["ignore-paths"].split(",")]
    skipped = yaml.safe_load((ROOT / ".codacy.yml").read_text(encoding="utf-8"))["exclude_paths"]
    folders = {p.removesuffix("**") for p in skipped if p.endswith("/**")}
    python = {f for f in folders if not f.startswith("apps/web/")}
    assert {f for f in python if any(p.match(f) for p in ours)} == python
    assert len(ours) == len(python)


def test_the_codacy_jobs_end_with_a_step_that_fails_on_findings() -> None:
    text = (ROOT / ".github" / "workflows" / "codacy.yml").read_text(encoding="utf-8")
    steps = yaml.safe_load(text)["jobs"]["analyse"]["steps"]
    last = steps[-1]
    assert "exit 1" in last["run"]
    assert "continue-on-error" not in last
    # It comes after the upload, so the code scanning page shows them as well.
    assert any("upload-sarif" in s.get("uses", "") for s in steps[:-1])
