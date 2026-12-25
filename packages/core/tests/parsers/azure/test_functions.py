"""Every function against the values its documentation gives."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
import yaml
from support.azure import Unknown, arm, outputs, write

from stackweight.parsers.azure.blanks import EvalError
from stackweight.parsers.azure.functions import BUILTINS

CASES = yaml.safe_load(Path(__file__).with_name("function_cases.yaml").read_text(encoding="utf-8"))[
    "functions"
]


def _run(directory: Path, case: dict[str, Any]) -> Any:
    if "bicep" in case:
        write(directory, {"main.bicep": f"param now string = {case['bicep']}\noutput o any = now"})
        return outputs(directory, "main.bicep")["o"]
    template = arm([], parameters={"p": {"type": "string", "defaultValue": f"[{case['arm']}]"}})
    template["outputs"] = {"o": {"type": "string", "value": "[parameters('p')]"}}
    return outputs(write(directory, {"t.json": template}), "t.json")["o"]


@pytest.mark.parametrize(
    "case",
    [
        pytest.param(case, id=f"{name}-{position}")
        for name, entry in CASES.items()
        for position, case in enumerate(entry["cases"])
    ],
)
def test_documented_example(case: dict[str, Any], tmp_path: Path) -> None:
    if case.get("error"):
        with pytest.raises(EvalError):
            _run(tmp_path, case)
        return
    got = _run(tmp_path, case)
    if "unknown" in case:
        assert isinstance(got, Unknown), got
        assert case["unknown"] in " ".join(got.reasons)
        return
    if "after" in case:
        assert isinstance(got, Unknown), got
        assert got.refs[0][1].endswith(case["after"])
        return
    assert got == case["result"]
    assert type(got) is type(case["result"])


def test_every_function_has_a_case() -> None:
    assert {b.name.lower() for b in BUILTINS.values()} <= {n.lower() for n in CASES}
