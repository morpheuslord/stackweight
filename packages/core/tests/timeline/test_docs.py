"""The examples in the documentation are valid definitions."""

import re
from pathlib import Path

import pytest
import yaml

from stackweight.load.schema import DefinitionDoc

PAGE = Path(__file__).parents[4] / "docs" / "definitions.md"
SECTIONS = ("Load profile", "How resources work", "Clients and goals")


@pytest.mark.parametrize("section", SECTIONS)
def test_an_example_is_valid(section: str) -> None:
    text = PAGE.read_text(encoding="utf-8").split(f"## {section}\n", 1)[1].split("\n## ", 1)[0]
    blocks = re.findall(r"```yaml\n(.*?)```", text, re.DOTALL)
    assert blocks
    for block in blocks:
        DefinitionDoc.model_validate({"version": 1, **yaml.safe_load(block)})
