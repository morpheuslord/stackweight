import importlib.util
import pathlib
import re

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "tools" / "ci" / "pypi_readme.py"
_spec = importlib.util.spec_from_file_location("pypi_readme", SCRIPT)
assert _spec is not None and _spec.loader is not None
pypi_readme = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(pypi_readme)

RAW = "https://raw.githubusercontent.com/morpheuslord/stackweight/main"
BLOB = "https://github.com/morpheuslord/stackweight/blob/main"


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("[guide](docs/definitions.md)", f"[guide]({BLOB}/docs/definitions.md)"),
        ("[prices](docs/a.md#prices)", f"[prices]({BLOB}/docs/a.md#prices)"),
        (
            "[assets](docs/assets)",
            "[assets](https://github.com/morpheuslord/stackweight/tree/main/docs/assets)",
        ),
        ("![shot](docs/a.png)", f"![shot]({RAW}/docs/a.png)"),
        (
            "[![License](https://img.shields.io/x)](LICENSE)",
            f"[![License](https://img.shields.io/x)]({BLOB}/LICENSE)",
        ),
        ('<img src="docs/a.svg" alt="a">', f'<img src="{RAW}/docs/a.svg" alt="a">'),
        ('<source srcset="docs/a.png">', f'<source srcset="{RAW}/docs/a.png">'),
        ("[a long\nname](docs/a.md)", f"[a long\nname]({BLOB}/docs/a.md)"),
        ("[site](https://example.com/a)", "[site](https://example.com/a)"),
        ("[planned](#planned)", "[planned](#planned)"),
        ("```\n[a](b.md)\n```", "```\n[a](b.md)\n```"),
    ],
)
def test_links_become_absolute(source: str, expected: str) -> None:
    assert pypi_readme.render(source) == pypi_readme.HEADER + expected


def test_committed_page_matches_the_readme() -> None:
    assert pypi_readme.main(["--check"]) == 0, "run: python tools/ci/pypi_readme.py"


def test_every_link_of_the_page_exists_in_the_repository() -> None:
    page = (ROOT / "packages/core/README.md").read_text(encoding="utf-8")
    pattern = re.compile(rf"(?:{re.escape(RAW)}|{re.escape(BLOB)})/([^)\"#\s]+)")
    paths = pattern.findall(page.replace("/tree/main/", "/blob/main/"))
    assert len(paths) > 10
    missing = [path for path in paths if not (ROOT / path).exists()]
    assert missing == []
