"""A release stops at a critical hole in the scanner image that nobody gave a reason for."""

from __future__ import annotations

import datetime
import importlib.util
import json
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).parents[4]
TODAY = datetime.datetime.now(datetime.UTC).date()


def _tool() -> Any:
    spec = importlib.util.spec_from_file_location(
        "scanner_holes", ROOT / "tools/ci/scanner_holes.py"
    )
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _hole(name: str, severity: str = "CRITICAL", fix: str = "2.0") -> dict[str, str]:
    package = {"PkgName": "lib", "InstalledVersion": "1.0", "FixedVersion": fix}
    return {"VulnerabilityID": name, "Severity": severity, **package}


@pytest.mark.parametrize(
    ("hole", "entry", "code"),
    [
        (_hole("CVE-1"), "", 1),
        (_hole("CVE-1", fix=""), "", 0),
        (_hole("CVE-1", severity="HIGH"), "", 0),
        (_hole("CVE-1"), f"until = {TODAY}", 0),
        (_hole("CVE-1"), "until = 2026-01-01", 1),
    ],
)
def test_what_stops_a_release(
    hole: dict[str, str], entry: str, code: int, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    report, known = tmp_path / "trivy.json", tmp_path / "holes.toml"
    found = {"Results": [{"Target": "x", "Vulnerabilities": [hole]}, {"Target": "y"}]}
    report.write_text(json.dumps(found), encoding="utf-8")
    line = f'[[holes]]\nid = "CVE-1"\nreason = "Nothing here calls it."\n{entry}\n'
    known.write_text(line if entry else "", encoding="utf-8")
    tool = _tool()
    assert tool.main([str(report), str(known)]) == code
    assert ("::error::" in capsys.readouterr().out) is bool(code)
    assert tool.main([str(report), str(known), "--only-say"]) == 0


def test_an_entry_needs_a_reason_and_a_last_day() -> None:
    with pytest.raises(ValueError, match="reason"):
        _tool().listed('[[holes]]\nid = "CVE-1"\nuntil = 2027-01-01')
    with pytest.raises(ValueError, match="last day"):
        _tool().listed('[[holes]]\nid = "CVE-1"\nreason = "Nothing here calls it."')


def test_the_list_that_is_released_is_one() -> None:
    _tool().listed((ROOT / "docker/scanner-holes.toml").read_text(encoding="utf-8"))
