"""Changing a load file leaves everything else as it was."""

import pytest
import yaml

from stackweight.define.text import LoadText, LoadTextError, flow_text
from stackweight.yamlsafe import YamlLoadError

FILE = """\
# Ours.
version: 1

drivers:
  users: {kind: count, value: 200}  # counted in May
  views:
    kind: rate
    value: 60
    every: day

actions:
  # The front page.
  view:
    rate: "drivers.views"
    request:
      at: web
      steps:
        - {do: compute, time: 4ms}   # measured

  share:
    rate: "1"
    ops: {api_request: 1}
    then:
      - {action: view}

# The end.
"""


def test_a_value_is_replaced_and_its_comment_stays() -> None:
    file = LoadText(FILE)
    file.set(("drivers", "users", "value"), 5000)
    file.set(("drivers", "views", "value"), 0.5)
    assert "users: {kind: count, value: 5000}  # counted in May\n" in file.text
    assert "    value: 0.5\n    every: day\n" in file.text
    assert file.text.count("\n") == FILE.count("\n")


def test_an_entry_goes_after_the_last_of_its_kind() -> None:
    file = LoadText(FILE)
    file.add(("drivers",), "peak_factor", {"kind": "count", "value": 3.0})
    file.add_all(("actions",), {"feed": {"rate": "1"}}, ["", "# New.", "feed:", '  rate: "1"'])
    expected = FILE.replace(
        "    every: day\n", "    every: day\n  peak_factor: {kind: count, value: 3}\n"
    ).replace(
        "      - {action: view}\n",
        '      - {action: view}\n\n  # New.\n  feed:\n    rate: "1"\n',
    )
    assert file.text == expected


def test_a_list_is_made_or_grows() -> None:
    file = LoadText(FILE)
    file.append(("actions", "view", "then"), {"action": "share", "through": "a:b[*]"})
    file.append(("actions", "share", "then"), {"action": "view", "times": 2.0})
    file.append(("usage",), {"target": "media", "figures": {"stored_bytes": "4TB"}})
    data = yaml.safe_load(file.text)
    assert data["actions"]["view"]["then"] == [{"action": "share", "through": "a:b[*]"}]
    assert data["actions"]["share"]["then"][1] == {"action": "view", "times": 2}
    assert data["usage"][0]["figures"] == {"stored_bytes": "4TB"}
    assert "# measured\n    then:\n" in file.text
    assert file.text.index("# The end.") > file.text.index("times: 2")


def test_an_entry_on_one_line_grows_on_that_line() -> None:
    file = LoadText("version: 1\nactions:\n  a: {rate: '1', ops: {x: 1}}\n  b: {rate: '2'}\n")
    file.append(("actions", "a", "then"), {"action": "b"})
    file.append(("actions", "a", "then"), {"action": "c"})
    assert "a: {rate: '1', ops: {x: 1}, then: [{action: b}, {action: c}]}\n" in file.text


@pytest.mark.parametrize("empty", ["drivers: {}\n", "drivers: {}  # none\n", ""])
def test_a_section_that_is_empty_or_missing(empty: str) -> None:
    file = LoadText(f"version: 1\n{empty}")
    file.add(("drivers",), "users", {"kind": "count", "value": 1.0})
    assert yaml.safe_load(file.text)["drivers"] == {"users": {"kind": "count", "value": 1}}


def test_a_file_without_an_end_of_line_and_one_with_windows_ends() -> None:
    file = LoadText("version: 1\ndrivers:\n  a: {kind: count, value: 1}")
    file.add(("drivers",), "b", {"kind": "count", "value": 2})
    assert yaml.safe_load(file.text)["drivers"].keys() == {"a", "b"}
    windows = LoadText(FILE.replace("\n", "\r\n"))
    windows.add(("drivers",), "b", {"kind": "count", "value": 2})
    assert yaml.safe_load(windows.text)["drivers"]["b"]["value"] == 2


def test_a_description_over_several_lines_is_not_cut() -> None:
    text = "version: 1\nactions:\n  a:\n    rate: '1'\n    description: |\n      One.\n      Two.\n"
    file = LoadText(text)
    file.append(("actions", "a", "then"), {"action": "b"})
    data = yaml.safe_load(file.text)["actions"]["a"]
    assert data["description"] == "One.\nTwo.\n"
    assert data["then"] == [{"action": "b"}]


def test_what_cannot_be_changed_safely_is_refused() -> None:
    shared = LoadText("version: 1\nactions:\n  a: &x {rate: '1'}\n  b: *x\n")
    with pytest.raises(LoadTextError, match="by hand"):
        shared.append(("actions", "a", "then"), {"action": "b"})
    with pytest.raises(LoadTextError, match="not a plain value"):
        shared.set(("actions", "a"), 1)
    with pytest.raises(LoadTextError):
        LoadText("- a\n- b\n")
    with pytest.raises(LoadTextError, match="is empty"):
        LoadText("version: 1\nactions:\n").add(("actions",), "a", {"rate": "1"})


def test_what_needs_quotes_gets_them() -> None:
    assert flow_text({"a": "yes", "b": "50ms", "c": "base:x[*]", "d": 2.0, "e": True}) == (
        '{a: "yes", b: 50ms, c: "base:x[*]", d: 2, e: true}'
    )


def test_an_escape_for_no_character_is_refused_with_its_line() -> None:
    for escape in (r"\U00110000", r"\uD800"):
        with pytest.raises(YamlLoadError, match=r"escape.* at line 2"):
            LoadText(f'version: 1\nnote: "{escape}"\n')


def test_a_character_written_in_two_halves_stays_as_it_was_written() -> None:
    file = LoadText('version: 1\nnote: "\\uD83D\\uDE00"\n')
    file.set(("version",), 2)
    assert file.text == 'version: 2\nnote: "\\uD83D\\uDE00"\n'
