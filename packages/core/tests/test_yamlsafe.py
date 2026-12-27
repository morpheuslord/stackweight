import contextlib
from collections.abc import Callable
from datetime import date
from itertools import pairwise
from pathlib import Path

import pytest
import yaml
from hypothesis import given, settings
from hypothesis import strategies as st
from yaml.nodes import MappingNode

from stackweight.errors import StackweightError
from stackweight.models.values import Unknown, first_unknown
from stackweight.parsers.kubernetes.documents import read_documents
from stackweight.yamlsafe import (
    MAX_YAML_ALIAS_NODES,
    MAX_YAML_ALIASES,
    MAX_YAML_BYTES,
    VAULT_REASON,
    MarkedDict,
    UnsafeText,
    VaultValue,
    YamlLimitExceeded,
    YamlLoadError,
    _describe,
    compose_yaml,
    load_yaml,
    load_yaml_all,
)


def billion_laughs(levels: int = 9) -> str:
    lines = ['a: &a ["lol","lol","lol","lol","lol","lol","lol","lol","lol"]']
    names = "abcdefghijklmnopqrstuvwxyz"
    for prev, cur in pairwise(names[:levels]):
        refs = ",".join([f"*{prev}"] * 9)
        lines.append(f"{cur}: &{cur} [{refs}]")
    return "\n".join(lines) + "\n"


def test_billion_laughs_rejected() -> None:
    with pytest.raises(YamlLimitExceeded, match="alias"):
        load_yaml(billion_laughs(9))


def test_small_alias_tree_is_allowed() -> None:
    data = load_yaml(billion_laughs(3))
    assert len(data["c"]) == 9
    assert data["c"][0] is data["b"]


def test_alias_limit_is_exact() -> None:
    doc = "base: &b 1\nitems:\n" + "".join("  - *b\n" for _ in range(10))
    assert len(load_yaml(doc, max_aliases=10)["items"]) == 10
    with pytest.raises(YamlLimitExceeded):
        load_yaml(doc, max_aliases=9)


def test_nested_aliases_count_their_expansion() -> None:
    # one alias to a node that itself holds 5 aliases expands to 6 references
    doc = "x: &x 1\ny: &y [*x, *x, *x, *x, *x]\nz: *y\n"
    assert load_yaml(doc, max_aliases=11)["z"] == [1, 1, 1, 1, 1]
    with pytest.raises(YamlLimitExceeded):
        load_yaml(doc, max_aliases=10)


def test_aliases_to_a_large_node_are_limited() -> None:
    items = ", ".join(str(i) for i in range(1000))
    doc = f"big: &big [{items}]\nuse: [{', '.join(['*big'] * 10)}]\n"
    assert len(load_yaml(doc)["use"]) == 10
    with pytest.raises(YamlLimitExceeded, match="nodes"):
        load_yaml(doc, max_alias_nodes=10_000)


def test_merges_count_copied_entries() -> None:
    keys = ", ".join(f"k{i}: {i}" for i in range(100))
    merges = "".join(f"m{i}: {{<<: *base}}\n" for i in range(20))
    doc = f"base: &base {{{keys}}}\n{merges}"
    assert load_yaml(doc)["m19"]["k99"] == 99
    with pytest.raises(YamlLimitExceeded, match="nodes"):
        load_yaml(doc, max_alias_nodes=20 * 200)


def test_recursive_alias_rejected() -> None:
    with pytest.raises(YamlLimitExceeded, match="recursive"):
        load_yaml("a: &a [1, *a]\n")


@pytest.mark.parametrize("doc", ["a: *nope\n", "*nope\n"])
def test_undefined_alias_is_load_error(doc: str) -> None:
    with pytest.raises(YamlLoadError, match="undefined alias"):
        load_yaml(doc)


def test_merge_keys_work() -> None:
    doc = "base: &base {size: t3.micro, count: 2}\nweb:\n  <<: *base\n  count: 3\n"
    assert load_yaml(doc)["web"] == {"size": "t3.micro", "count": 3}


def test_aliases_count_across_documents() -> None:
    doc = "---\na: &a 1\nb: *a\n---\na: &a 2\nb: *a\n"
    assert load_yaml_all(doc, max_aliases=2) == [{"a": 1, "b": 1}, {"a": 2, "b": 2}]
    with pytest.raises(YamlLimitExceeded):
        load_yaml_all(doc, max_aliases=1)


def test_vault_tag_becomes_vault_value() -> None:
    doc = "password: !vault |\n  $ANSIBLE_VAULT;1.1;AES256\n  6162636465\nuser: admin\n"
    data = load_yaml(doc)
    assert isinstance(data["password"], VaultValue)
    assert isinstance(data["password"], Unknown)
    assert data["password"].reasons == {VAULT_REASON}
    assert data["user"] == "admin"
    found = first_unknown(data["user"], data["password"])
    assert found is not None
    assert found.reasons == {VAULT_REASON}


def test_vault_value_keeps_no_ciphertext() -> None:
    value = load_yaml("p: !vault secret-ciphertext\n")["p"]
    assert "secret-ciphertext" not in repr(value)


def test_unsafe_tag_keeps_text_marked() -> None:
    value = load_yaml('cmd: !unsafe \'{{ lookup("pipe", "id") }}\'\n')["cmd"]
    assert isinstance(value, UnsafeText)
    assert value == '{{ lookup("pipe", "id") }}'


def test_unsafe_tag_on_collection_rejected() -> None:
    with pytest.raises(YamlLoadError, match="unsafe"):
        load_yaml("cmd: !unsafe [a, b]\n")


@pytest.mark.parametrize(
    "doc",
    [
        "!!python/object/apply:os.system ['touch {marker}']",
        "!!python/object/new:os.system ['touch {marker}']",
        "!!python/name:os.system",
        "!!python/module:os",
        "!!python/tuple [1, 2]",
        "x: !!python/object:collections.OrderedDict {{}}",
    ],
)
def test_python_object_tag_rejected(tmp_path: Path, doc: str) -> None:
    marker = tmp_path / "pwned"
    with pytest.raises(YamlLoadError, match="not allowed"):
        load_yaml(doc.format(marker=marker))
    assert not marker.exists()


@pytest.mark.parametrize("doc", ["x: !Ref MyBucket\n", "x: !GetAtt [a, b]\n", "!custom {a: 1}\n"])
def test_unknown_local_tags_rejected(doc: str) -> None:
    with pytest.raises(YamlLoadError, match="not allowed"):
        load_yaml(doc)


def test_plain_document_loads() -> None:
    doc = """
- hosts: web
  vars:
    size: t3.micro
    count: 3
    enabled: true
    ratio: 0.5
    nothing: null
  tasks:
    - name: create
      amazon.aws.ec2_instance:
        instance_type: "{{ size }}"
"""
    assert load_yaml(doc) == [
        {
            "hosts": "web",
            "vars": {
                "size": "t3.micro",
                "count": 3,
                "enabled": True,
                "ratio": 0.5,
                "nothing": None,
            },
            "tasks": [
                {"name": "create", "amazon.aws.ec2_instance": {"instance_type": "{{ size }}"}}
            ],
        }
    ]


def test_standard_tags_still_work() -> None:
    data = load_yaml("a: !!str 1\nb: !!int '2'\nc: !!set {x, y}\nd: !!binary aGk=\n")
    assert data == {"a": "1", "b": 2, "c": {"x", "y"}, "d": b"hi"}


def test_empty_documents() -> None:
    assert load_yaml("") is None
    assert load_yaml_all("") == []


def test_single_document_required() -> None:
    with pytest.raises(YamlLoadError):
        load_yaml("a: 1\n---\nb: 2\n")


def test_load_all_returns_every_document() -> None:
    assert load_yaml_all("a: 1\n---\nb: 2\n") == [{"a": 1}, {"b": 2}]


def test_size_limit() -> None:
    with pytest.raises(YamlLimitExceeded, match="bytes"):
        load_yaml("a: " + "x" * 100, max_bytes=50)


def test_size_limit_counts_encoded_bytes() -> None:
    text = "a: " + "é" * 30  # 33 characters, 63 bytes
    with pytest.raises(YamlLimitExceeded):
        load_yaml(text, max_bytes=40)
    assert load_yaml(text, max_bytes=63) == {"a": "é" * 30}


def test_size_limit_applies_to_load_all() -> None:
    with pytest.raises(YamlLimitExceeded):
        load_yaml_all("a: 1\n---\nb: 2\n", max_bytes=5)


def test_depth_limit() -> None:
    doc = "[" * 40 + "]" * 40
    assert load_yaml(doc, max_depth=40) is not None
    with pytest.raises(YamlLimitExceeded, match="nested"):
        load_yaml(doc, max_depth=39)


def test_runaway_nesting_without_depth_limit_still_fails_cleanly() -> None:
    with pytest.raises(YamlLimitExceeded, match="nested"):
        load_yaml("[" * 20000 + "]" * 20000, max_depth=10**9)


def test_syntax_error_reports_position_without_content() -> None:
    with pytest.raises(YamlLoadError) as info:
        load_yaml("key: value\nsecret-token-123: [unclosed\n")
    assert "line" in str(info.value)
    assert "secret-token-123" not in str(info.value)


def test_unacceptable_character_reports_position() -> None:
    with pytest.raises(YamlLoadError, match="character 4"):
        load_yaml("a: \x07")


def test_error_without_position() -> None:
    assert _describe(yaml.MarkedYAMLError(problem="broken")) == "broken at unknown position"


def test_errors_are_stackweight_errors() -> None:
    assert issubclass(YamlLimitExceeded, YamlLoadError)
    assert issubclass(YamlLoadError, StackweightError)


def test_defaults_match_spec() -> None:
    assert MAX_YAML_ALIASES == 1000
    assert MAX_YAML_BYTES == 10_485_760
    assert MAX_YAML_ALIAS_NODES == 100_000


@pytest.mark.parametrize("name", ["max_aliases", "max_bytes", "max_depth", "max_alias_nodes"])
def test_limits_must_be_positive(name: str) -> None:
    with pytest.raises(ValueError, match=name):
        load_yaml("a: 1", **{name: 0})


def test_safe_loader_is_not_modified() -> None:
    load_yaml("a: !vault x\n")
    with pytest.raises(yaml.constructor.ConstructorError):
        yaml.safe_load("a: !vault x\n")


# --- properties -----------------------------------------------------------------------------

# U+FFFD stands for the character 0: test_nothing_read_holds_the_character_that_databases_refuse.
_text = st.text(st.characters(exclude_categories=["Cs"], exclude_characters="\0"))
_json = st.recursive(
    st.none()
    | st.booleans()
    | st.integers()
    | st.floats(allow_nan=False, allow_infinity=False)
    | _text,
    lambda inner: st.lists(inner, max_size=4) | st.dictionaries(_text, inner, max_size=4),
    max_leaves=20,
)


@settings(max_examples=200, deadline=None)
@given(_json)
def test_round_trips_safe_dump(value: object) -> None:
    assert load_yaml(yaml.safe_dump(value)) == value


@settings(max_examples=500, deadline=None)
@given(st.text(alphabet=st.sampled_from(list("ab:- \n[]{}&*!|>'\"#%@`,?.0\t")), max_size=60))
def test_arbitrary_text_raises_only_yaml_load_error(text: str) -> None:
    with contextlib.suppress(YamlLoadError):
        load_yaml_all(text)


@settings(max_examples=300, deadline=None)
@given(st.text(max_size=80))
def test_any_unicode_text_raises_only_yaml_load_error(text: str) -> None:
    with contextlib.suppress(YamlLoadError):
        load_yaml_all(text)


def test_timestamps_as_text_keeps_dates_as_written() -> None:
    doc = "d: 2026-01-01\nt: 2001-12-14t21:59:43.10-05:00\nn: 3\n"
    data = load_yaml(doc, timestamps_as_text=True)
    assert data == {"d": "2026-01-01", "t": "2001-12-14t21:59:43.10-05:00", "n": 3}
    assert load_yaml_all("a: 2026-01-01\n", timestamps_as_text=True) == [{"a": "2026-01-01"}]
    assert not isinstance(load_yaml("d: 2026-01-01\n")["d"], str)


def test_track_lines_marks_mappings_with_their_line() -> None:
    doc = "- name: one\n  x: 1\n\n- name: two\n  nested:\n    a: 1\n"
    data = load_yaml(doc, track_lines=True)
    assert data == [{"name": "one", "x": 1}, {"name": "two", "nested": {"a": 1}}]
    assert isinstance(data[0], MarkedDict)
    assert [item.line for item in data] == [1, 4]
    assert data[1]["nested"].line == 6


def test_track_lines_keeps_merges_and_limits() -> None:
    data = load_yaml("base: &b {a: 1}\nother:\n  <<: *b\n  c: 2\n", track_lines=True)
    assert data["other"] == {"a": 1, "c": 2} and data["other"].line == 3
    with pytest.raises(YamlLimitExceeded):
        load_yaml(billion_laughs(9), track_lines=True, timestamps_as_text=True)
    with pytest.raises(YamlLoadError):
        load_yaml("!!python/object:os.system {}", track_lines=True)


def test_marked_dict_line_defaults_to_none() -> None:
    assert MarkedDict(a=1).line is None


def test_compose_keeps_foreign_tags_and_lines() -> None:
    node = compose_yaml("a: !Sub '${b}'\nc: [!Ref d]\n")
    assert isinstance(node, MappingNode)
    (_, first), (key, second) = node.value
    assert (first.tag, first.value) == ("!Sub", "${b}")
    assert (key.start_mark.line, second.value[0].tag) == (1, "!Ref")
    assert compose_yaml("") is None


@pytest.mark.parametrize(
    "text",
    ["a: [", "a: 1\n---\nb: 2\n", "a: &x [*x]", "a: \x00", "\t- a", "a: *nowhere"],
)
def test_compose_refuses_what_load_refuses(text: str) -> None:
    with pytest.raises(YamlLoadError):
        compose_yaml(text)


def test_compose_keeps_the_limits() -> None:
    with pytest.raises(YamlLimitExceeded):
        compose_yaml(billion_laughs(9))
    with pytest.raises(YamlLimitExceeded):
        compose_yaml("[" * 300 + "]" * 300)
    with pytest.raises(YamlLimitExceeded):
        compose_yaml("a: 1\n" * 100, max_bytes=50)


@settings(max_examples=300, deadline=None)
@given(st.text(max_size=80))
def test_compose_raises_only_yaml_load_error(text: str) -> None:
    with contextlib.suppress(YamlLoadError):
        compose_yaml(text)


READERS = [load_yaml, load_yaml_all, compose_yaml]


@pytest.mark.parametrize("read", READERS)
@pytest.mark.parametrize("escape", [r"\U00110000", r"\UFFFFFFFF", r"\uD800", r"\uDE00\uD83D"])
def test_an_escape_for_no_character_is_refused_with_its_line(
    read: Callable[[str], object], escape: str
) -> None:
    with pytest.raises(YamlLoadError, match=r"escape.* at line 2"):
        read(f'a: 1\nb: "x{escape}"\n')


def test_two_halves_of_a_character_are_joined() -> None:
    text = r'{"a": "\uD83D\uDE00", "b": "\\uD800", "c": 1}'
    whole = {"a": "\U0001f600", "b": r"\uD800", "c": 1}
    assert load_yaml(text) == whole
    assert load_yaml_all(text) == [whole]
    node = compose_yaml(text)
    assert isinstance(node, MappingNode)
    assert node.value[0][1].value == "\U0001f600"
    # Without double quotes it is text like any other.
    assert load_yaml(r"a: \uD800") == load_yaml(r"a: '\uD800'") == {"a": r"\uD800"}


def test_nothing_read_holds_the_character_that_databases_refuse() -> None:
    for escape in (r"\0", r"\x00", r"\u0000", r"\U00000000"):
        assert load_yaml(f'a: "x{escape}y"') == {"a": "x\ufffdy"}


@pytest.mark.parametrize("read", READERS)
def test_half_a_character_in_the_text_itself_is_refused(read: Callable[[str], object]) -> None:
    with pytest.raises(YamlLoadError, match="character 4"):
        read("a: \ud800")


@pytest.mark.parametrize(
    ("value", "problem"),
    [
        ("2026-13-45", "not a valid date"),
        ("2026-02-28T10:00:00+99:99", "not a valid date"),
        ("!!timestamp x", "not a valid date"),
        ("!!int x", "not a valid whole number"),
        ('!!int "-"', "not a valid whole number"),
        ("1" * 5000, "not a valid whole number"),
        ("0x" + "f" * 5000, "a number that is too long"),
        ("!!float x", "not a valid number"),
        ("!!bool x", "not true or false"),
    ],
)
def test_a_value_that_is_not_what_it_looks_like_is_refused(value: str, problem: str) -> None:
    with pytest.raises(YamlLoadError, match=f"{problem} at line 2, column 4"):
        load_yaml(f"a: 1\nb: {value}\n")


def test_a_version_that_is_too_long_is_refused() -> None:
    with pytest.raises(YamlLoadError, match=r"version .* at line 1"):
        load_yaml(f"%YAML 1.{'1' * 5000}\n--- a\n")


def test_values_of_every_kind_are_still_read() -> None:
    text = "[2026-02-28, 0x1F, 0b11, 017, 1_000, 1:30, .5, 1e3, .inf, yes, !!int '7', !!float '1']"
    assert load_yaml(text) == [
        date(2026, 2, 28), 31, 3, 15, 1000, 90, 0.5, "1e3", ".inf", True, 7, 1.0,
    ]  # fmt: skip


@pytest.mark.parametrize("text", ['!!%c0%a022: "a"', "a: !<%ff> b", "!e%fe 1"])
def test_a_tag_with_bytes_that_are_no_text_is_an_error(text: str) -> None:
    with pytest.raises(YamlLoadError):
        load_yaml(text)
    assert [d.problem is not None for d in read_documents(text)] == [True]
