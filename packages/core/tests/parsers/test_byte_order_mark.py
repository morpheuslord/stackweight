"""Files that start with a byte order mark, as Notepad saves them, are read like any other."""

import shutil
from pathlib import Path

import pytest

from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack

STACKS = Path(__file__).resolve().parents[1] / "fixtures" / "stacks"
MARK = b"\xef\xbb\xbf"


@pytest.mark.parametrize(
    "name",
    [
        "terraform/aws_test_stack",
        "ansible/aws_test_stack",
        "cloudformation/aws_test_stack",
        "arm/azure_web",
        "bicep/azure_web",
        "kubernetes/shop",
        "kubernetes/chart",
    ],
)
def test_the_same_stack_with_and_without_a_mark(name: str, tmp_path: Path) -> None:
    marked = tmp_path / "marked" / Path(name).name
    plain = tmp_path / "plain" / Path(name).name
    for folder in (marked, plain):
        shutil.copytree(STACKS / name, folder)
    for file in marked.rglob("*"):
        if file.is_file():
            file.write_bytes(MARK + file.read_bytes())
    found, expected = (parse_stack(folder, ParseOptions()) for folder in (marked, plain))
    assert expected.resources
    assert found.resources == expected.resources
    assert found.edges == expected.edges
    assert found.warnings == expected.warnings
