"""The examples in the guides must be read, and must cost, what the guides show."""

from __future__ import annotations

import itertools
import re
from pathlib import Path

import pytest
from support.azure import write
from support.fixture_snapshot import azure_snapshot
from typer.testing import CliRunner

from stackweight.cli.app import app

GUIDES = Path(__file__).parents[5] / "docs" / "getting-started"
BLOCK = re.compile(r"^```(\w+)\n(.*?)^```$", re.DOTALL | re.MULTILINE)
FILES = {
    "azure-arm.md": ["web-arm/azuredeploy.json", "web-arm/azuredeploy.parameters.json"],
    "bicep.md": [
        "web-bicep/main.bicep",
        "web-bicep/modules/machine.bicep",
        "web-bicep/main.bicepparam",
        "web-bicep/main.prod.bicepparam",
    ],
}


def example(guide: str, directory: Path) -> list[tuple[list[str], str]]:
    """Write the files of a guide and return its estimates: the arguments and the output."""
    blocks = BLOCK.findall((GUIDES / guide).read_text(encoding="utf-8"))
    sources = [body for language, body in blocks if language in ("json", "bicep")]
    write(directory, dict(zip(FILES[guide], sources, strict=True)))
    found = []
    for (language, command), (_, output) in itertools.pairwise(blocks):
        words = command.replace("\\\n", " ").split()
        if language == "sh" and words[:2] == ["stackweight", "estimate"] and "Total:" in output:
            found.append((words[1:], output))
    return found


@pytest.mark.parametrize("guide", sorted(FILES))
def test_the_guide_shows_what_the_command_prints(
    guide: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    azure_snapshot(tmp_path).rename(tmp_path / "azure-fixture.jsonl.gz")
    estimates = example(guide, tmp_path)
    assert len(estimates) == 2
    for arguments, output in estimates:
        result = CliRunner().invoke(app, arguments)
        assert result.exit_code == 0, result.output

        def shown(text: str) -> list[str]:  # the price file is named by the time it was made
            return [x.rstrip() for x in text.splitlines() if x and not x.startswith("Prices:")]

        assert shown(result.stdout) == shown(output)
