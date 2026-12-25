"""YAML read by libyaml gives what PyYAML's own reader gives."""

from pathlib import Path
from typing import Any

import pytest
import yaml
from hypothesis import given, settings
from hypothesis import strategies as st

from stackweight import yamlsafe
from stackweight.yamlsafe import MarkedDict, YamlLoadError, load_yaml_all

pytestmark = pytest.mark.skipif(not yaml.__with_libyaml__, reason="PyYAML without libyaml")

ROOT = Path(__file__).resolve().parents[3]
PIECES = (
    *("a", "b: ", "- ", "\n", "\n  ", "\n    ", "[", "]", "{", "}", ", ", "# c", "'", '"', "|\n"),
    *(">-\n", "&x ", "*x", "!vault ", "!unsafe ", "!!str ", "1", "1.5", "012", "yes", "~", "? "),
    *("2020-01-01", ": ", ":", "\t", "  ", "---\n", "...\n", "\\n", "é", "\u2028", "\ufeff", "!"),
    *("\r\n", "<<: ", "@", "%", "1:30", "0x1F", ".inf", "\x07", "\U0001f600", "a\n\n\nb"),
)


def shown(value: Any) -> Any:
    """Return a value with its types, key order and line numbers, all comparable."""
    if isinstance(value, dict):
        line = value.line if isinstance(value, MarkedDict) else None
        return (line, [(shown(k), shown(v)) for k, v in value.items()])
    if isinstance(value, list):
        return [shown(v) for v in value]
    return (type(value).__name__, repr(value))


def both(text: str, **options: bool) -> tuple[Any, Any]:
    """Load with libyaml first, and with PyYAML's own reader alone; errors as their text."""
    out = []
    for loaders in (dict(yamlsafe._FAST_LOADERS), {}):
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(yamlsafe, "_FAST_LOADERS", loaders)
            try:
                out.append(shown(load_yaml_all(text, **options)))
            except YamlLoadError as error:
                out.append(f"{type(error).__name__}: {error}")
    return out[0], out[1]


@pytest.mark.parametrize("track_lines", [False, True])
@pytest.mark.parametrize("timestamps_as_text", [False, True])
def test_files_read_the_same(track_lines: bool, timestamps_as_text: bool) -> None:
    folders = ("packages/core/src/stackweight/catalog", "packages/core/tests/fixtures/stacks")
    files = [f for folder in folders for f in (ROOT / folder).rglob("*.y*ml")]
    assert len(files) > 100
    every = track_lines and not timestamps_as_text
    for file in files[:: 1 if every else 9]:
        text = file.read_text("utf-8", errors="replace")
        fast, slow = both(text, track_lines=track_lines, timestamps_as_text=timestamps_as_text)
        assert fast == slow, file


@settings(max_examples=600, deadline=None)
@given(st.lists(st.sampled_from(PIECES), min_size=1, max_size=14).map("".join))
def test_what_the_own_reader_reads_reads_the_same(text: str) -> None:
    fast, slow = both(text, track_lines=True)
    if not isinstance(slow, str) or isinstance(fast, str):
        assert fast == slow
