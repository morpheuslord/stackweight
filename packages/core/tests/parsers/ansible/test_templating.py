"""Sandboxed templating: native values, filters, unknowns and the sandbox limits."""

import time

import pytest

from stackweight.models.values import Unknown
from stackweight.parsers.ansible import templating
from stackweight.parsers.ansible.templating import (
    OMIT,
    Templar,
    find_unknown,
    is_template,
    strip_unknown,
)
from stackweight.yamlsafe import UnsafeText, VaultValue


@pytest.fixture
def t() -> Templar:
    return Templar()


def reasons(value: object) -> set[str]:
    assert isinstance(value, Unknown), value
    return set(value.reasons)


def test_native_int_from_single_expression(t: Templar) -> None:
    assert t.render("{{ n }}", {"n": 3}) == 3
    assert t.render("{{ n + 1 }}", {"n": 3}) == 4
    assert t.render("size-{{ n }}", {"n": 3}) == "size-3"
    assert t.render(" {{ n }}", {"n": 3}) == " 3"
    assert t.render("{{ [1, 2] }}", {}) == [1, 2]
    assert t.render("{{ {'a': n} }}", {"n": 1}) == {"a": 1}


def test_renders_nested_values_and_variables_lazily(t: Templar) -> None:
    variables = {"env": "prod", "name": "app-{{ env }}", "cfg": {"n": "{{ name }}"}}
    assert t.render({"x": ["{{ cfg.n }}", 1, None, True]}, variables) == {
        "x": ["app-prod", 1, None, True]
    }
    assert t.render("{{ cfg }}", variables) == {"n": "app-prod"}
    assert t.render(1.5, {}) == 1.5
    assert t.render(("a",), {}) == ["a"]


def test_default_filter(t: Templar) -> None:
    assert t.render("{{ missing | default('x') }}", {}) == "x"
    assert t.render("{{ missing | d(5) }}", {}) == 5
    assert t.render("{{ v | default('x') }}", {"v": "set"}) == "set"
    assert t.render("{{ a.b.c | default(1) }}", {}) == 1
    assert t.render("{{ missing | default(omit) }}", {}) == OMIT


def test_combine_filter(t: Templar) -> None:
    variables = {"a": {"x": 1, "n": {"p": 1}}, "b": {"y": 2, "n": {"q": 2}}}
    assert t.render("{{ a | combine(b) }}", variables) == {"x": 1, "y": 2, "n": {"q": 2}}
    assert t.render("{{ a | combine(b, recursive=True) }}", variables) == {
        "x": 1,
        "y": 2,
        "n": {"p": 1, "q": 2},
    }
    assert t.render("{{ {'l': [1]} | combine({'l': [2]}, list_merge='append') }}", {}) == {
        "l": [1, 2]
    }
    assert t.render("{{ {'l': [1]} | combine({'l': [2]}, list_merge='prepend') }}", {}) == {
        "l": [2, 1]
    }
    keep = "{{ {'l': [1]} | combine({'l': [2]}, list_merge='keep') }}"
    assert t.render(keep, {}) == {"l": [1]}
    assert t.render("{{ [{'a': 1}, [{'b': 2}]] | combine }}", {}) == {"a": 1, "b": 2}
    assert isinstance(t.render("{{ {} | combine(1) }}", {}), Unknown)
    assert isinstance(
        t.render("{{ {'l': [1]} | combine({'l': [2]}, list_merge='x') }}", {}), Unknown
    )


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("{{ 'yes' | bool }}", True),
        ("{{ 0 | bool }}", False),
        ("{{ True | bool }}", True),
        ("{{ '3' | int }}", 3),
        ("{{ '1.5' | float }}", 1.5),
        ("{{ 3 | string }}", "3"),
        ("{{ 'Ab' | lower }}{{ 'b' | upper }}", "abB"),
        ("{{ ['a', 'b'] | join(',') }}", "a,b"),
        ("{{ 'a,b' | split(',') }}", ["a", "b"]),
        ("{{ {'k': 1} | dict2items }}", [{"key": "k", "value": 1}]),
        ("{{ [{'key': 'k', 'value': 1}] | items2dict }}", {"k": 1}),
        ("{{ {'a': 1} | to_json }}", '{"a": 1}'),
        ("{{ {'a': 1} | to_nice_json }}", '{\n    "a": 1\n}'),
        ("{{ '{\"a\": [1]}' | from_json }}", {"a": [1]}),
        ("{{ {'a': 1} | to_yaml }}", "{a: 1}\n"),
        ("{{ 'a: [1, 2]' | from_yaml }}", {"a": [1, 2]}),
        ("{{ 'web-01' | regex_replace('-(\\\\d+)', '_\\\\1') }}", "web_01"),
        ("{{ 'web-01' | regex_search('\\\\d+') }}", "01"),
        ("{{ 'web-01' | regex_search('(?P<n>\\\\d+)', '\\\\g<n>', '\\\\1') }}", ["01", "01"]),
        ("{{ 'web' | regex_search('\\\\d') }}", None),
        ("{{ 'ABC' | regex_search('b', ignorecase=True) }}", "B"),
        ("{{ x | ternary('a', 'b') }}", "a"),
        ("{{ None | ternary('a', 'b', 'n') }}", "n"),
        ("{{ [1, 2, 2] | length }}", 3),
        ("{{ [1, 2] | first }}{{ [1, 2] | last }}", "12"),
        ("{{ [1, 2, 2] | unique }}", [1, 2]),
        ("{{ [1, 2] | union([2, 3]) }}", [1, 2, 3]),
        ("{{ [1, 2, 3] | difference([2]) }}", [1, 3]),
        ("{{ [1, 2, 3] | intersect([2, 3, 4]) }}", [2, 3]),
        ("{{ [1, 2] | symmetric_difference([2, 3]) }}", [1, 3]),
        ("{{ [1, 2] | zip(['a', 'b']) }}", [[1, "a"], [2, "b"]]),
        ("{{ [1, [2, [3, None]]] | flatten }}", [1, 2, 3]),
        ("{{ [1, [2, [3]]] | flatten(levels=1) }}", [1, 2, [3]]),
        ("{{ [1, None] | flatten(skip_nulls=False) }}", [1, None]),
        ("{{ 'aXa' | replace('a', 'b') }}", "bXb"),
        ("{{ 'aaa' | replace('a', 'b', 1) }}", "baa"),
        ("{{ 'aaa'.replace('a', 'b') ~ '-'.join(['x', 'y']) ~ ' A '.strip() }}", "bbbx-yA"),
        ("{{ '%s-%d' % ('a', 1) }}{{ '{}!'.format('b') }}", "a-1b!"),
        ("{{ 'ab' + 'c' }}{{ [1] + [2] }}{{ 2 ** 3 }}{{ 'x' * 2 }}", "abc[1, 2]8xx"),
        ("{{ ['b', 'a'] | sort | map('upper') | list }}", ["A", "B"]),
        ("{{ {'a': 1}.items() | list }}", [["a", 1]]),
        ("{{ range(3) }}", [0, 1, 2]),
        ("{{ dict(a=1) }}", {"a": 1}),
        ("{{ x | mandatory }}", True),
        ("{% if x %}on{% else %}off{% endif %}", "on"),
        ("{% for i in [1, 2] %}{{ i }}{% endfor %}", "12"),
        ("{# comment #}done", "done"),
    ],
)
def test_filters_and_expressions(t: Templar, source: str, expected: object) -> None:
    assert t.render(source, {"x": True}) == expected


def test_undefined_is_unknown(t: Templar) -> None:
    assert reasons(t.render("{{ nope }}", {})) == {"undefined variable: nope"}
    assert reasons(t.render("a-{{ nope }}", {})) == {"undefined variable: nope"}
    assert reasons(t.render("{{ cfg.nope }}", {"cfg": {}})) == {"undefined attribute: nope"}
    assert reasons(t.render("{{ ansible_hostname }}", {})) == {
        "runtime fact not available: ansible_hostname"
    }
    assert reasons(t.render("{{ nope | upper }}", {})) == {"undefined variable: nope"}
    assert reasons(t.render("{{ [1] | union(nope) }}", {})) == {"undefined variable: nope"}
    assert t.render("{{ nope is defined }}", {}) is False


def test_lookup_is_unknown(t: Templar) -> None:
    assert reasons(t.render("{{ lookup('env', 'HOME') }}", {})) == {"lookup not evaluated: env"}
    assert reasons(t.render("{{ query('file', '/etc/passwd') | first }}", {})) == {
        "lookup not evaluated: file"
    }
    assert reasons(t.render("x-{{ q('pipe', 'id') }}", {})) == {"lookup not evaluated: pipe"}
    assert reasons(t.render("{{ lookup('env', 'X') | default('d') }}", {})) == {
        "lookup not evaluated: env"
    }


@pytest.mark.parametrize(
    "source",
    [
        "{{ ''.__class__.__mro__ }}",
        "{{ ''.__class__ }}",
        "{{ cycler.__init__.__globals__ }}",
        "{{ x.__class__.__base__.__subclasses__() }}",
        "{{ [].append }}",
        "{% include 'x' %}",
        "{% import 'x' as y %}",
        "{% extends 'x' %}",
        "{% macro m() %}{{ m() }}{% endmacro %}{{ m() }}",
        "{% for a in [1] %}{% for b in [1] %}{% endfor %}{% endfor %}",
        "{% for a in [1] recursive %}{% endfor %}",
        "{{ 'a' * 100000000 }}",
        "{{ [1] * 100000000 }}",
        "{{ 2 ** 100000 }}",
        "{{ range(100000000) | list }}",
        "{% for i in range(9000) %}{{ big }}{% endfor %}",
        "{{ big ~ big }}",
        "{{ ([big] * 5) | join(big) }}",
        "{{ big.join([big, big]) }}",
        "{{ big | replace('a', big) }}",
        "{{ 'x' * 5000 ~ '{{' }}" + "a" * 70000,
        "{{ 'a'.ljust(100000000) }}",
        "{{ 'a'.center(10) }}",
        "{{ big.replace('', big) }}",
        "{{ '%99999999s' % 1 }}",
        "{{ '{:99999999}'.format(1) }}",
        "{{ (big ~ big) ~ (big ~ big) }}",
    ],
)
def test_sandbox_blocks_dunder_access(t: Templar, source: str) -> None:
    result = t.render(source, {"x": 1, "big": "a" * 600_000})
    assert isinstance(result, Unknown), result
    assert result.reason_text().startswith("template blocked"), result.reason_text()


def test_time_budget_stops_a_slow_render(t: Templar, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(templating, "RENDER_SECONDS", -1.0)
    result = t.render("{{ [1, 2] | map('string') | list }}", {})
    assert reasons(result) == {"template blocked: render took longer than the time budget"}


def test_slow_regex_is_blocked(t: Templar) -> None:
    started = time.monotonic()
    result = t.render("{{ s | regex_search('(a|aa)+b') }}", {"s": "a" * 40})
    assert reasons(result) == {"template blocked: regex_search: regular expression took too long"}
    result = t.render("{{ s | regex_replace('(a|aa)+b', 'x') }}", {"s": "a" * 40})
    assert reasons(result) == {"template blocked: regex_replace: regular expression took too long"}
    assert time.monotonic() - started < 5


def test_vault_marker_is_unknown(t: Templar) -> None:
    variables = {"secret": VaultValue(), "db": {"password": VaultValue()}}
    assert reasons(t.render("{{ secret }}", variables)) == {"ansible vault encrypted"}
    assert reasons(t.render("pw={{ db.password }}", variables)) == {"ansible vault encrypted"}
    assert reasons(t.render("{{ secret | default('x') }}", variables)) == {
        "ansible vault encrypted"
    }
    assert reasons(t.render("{{ secret == 'a' }}", variables)) == {"ansible vault encrypted"}
    assert t.render("{{ secret is defined }}", variables) is True
    assert reasons(t.render(VaultValue(), {})) == {"ansible vault encrypted"}


def test_unknown_parts_stay_where_they_are(t: Templar) -> None:
    variables = {"secret": VaultValue(), "env": "prod"}
    result = t.render({"a": "{{ env }}", "b": ["{{ secret }}", "x"]}, variables)
    assert result == {"a": "prod", "b": [Unknown.of("ansible vault encrypted"), "x"]}
    assert find_unknown(result) == Unknown.of("ansible vault encrypted")
    assert strip_unknown(result) == {"a": "prod", "b": [None, "x"]}
    assert find_unknown({"a": 1}) is None
    reread = t.render("{{ wrapper }}", {"wrapper": "{{ secret }}", **variables})
    assert reasons(reread) == {"ansible vault encrypted"}
    assert reasons(t.render("{{ wrapper.b[0] }}", {"wrapper": result})) == {
        "ansible vault encrypted"
    }


def test_variable_cycles_are_unknown(t: Templar) -> None:
    result = t.render("{{ a }}", {"a": "{{ b }}", "b": "{{ a }}"})
    assert reasons(result) == {"variable refers to itself: a"}
    deep = {f"v{i}": f"{{{{ v{i + 1} }}}}" for i in range(60)}
    deep["v60"] = "end"
    assert reasons(t.render("{{ v0 }}", deep)) == {"variables nested deeper than 50"}


def test_unsupported_filter_and_syntax_errors(t: Templar) -> None:
    assert reasons(t.render("{{ x | json_query('a') }}", {"x": 1})) == {
        "filter not supported: json_query"
    }
    assert reasons(t.render("{{ x is nonsense }}", {"x": 1})) == {"test not supported: nonsense"}
    assert reasons(t.render("{{ x | wordwrap }}", {"x": 1})) == {"filter not supported: wordwrap"}
    assert reasons(t.render("{{ x ", {"x": 1})) == {"template syntax error: line 1"}
    assert reasons(t.render("{{ 1 / 0 }}", {})) == {"template error: ZeroDivisionError"}
    assert reasons(t.render("{{ ': [' | from_yaml }}x", {})) == {"template error: ValueError"}
    assert reasons(t.render("{{ ': [' | from_yaml }}", {})) == {"template error: ValueError"}
    assert reasons(t.render("{{ x | regex_search('a', 'bad') }}", {"x": "a"})) == {
        "template error: ValueError"
    }
    assert reasons(t.render("{{ lookup }}", {})) == {"template result is not data: function"}


def test_unsafe_text_is_not_templated(t: Templar) -> None:
    assert t.render(UnsafeText("{{ x }}"), {"x": 1}) == "{{ x }}"
    assert not is_template(UnsafeText("{{ x }}"))
    assert is_template("{% if x %}{% endif %}")
    assert not is_template(3)


def test_evaluate_conditions(t: Templar) -> None:
    assert t.evaluate("env == 'prod'", {"env": "prod"}) is True
    assert t.evaluate("{{ env == 'dev' }}", {"env": "prod"}) is False
    assert reasons(t.evaluate("created.changed", {"created": VaultValue()})) == {
        "ansible vault encrypted"
    }


def test_non_finite_and_odd_values(t: Templar) -> None:
    assert reasons(t.render(float("inf"), {})) == {"number is not finite"}
    assert reasons(t.render("{{ 'inf' | float }}", {})) == {"number is not finite"}
    assert t.render(b"raw", {}) == "b'raw'"


def test_extra_filters_and_cache(t: Templar) -> None:
    custom = Templar({"double": lambda v: v * 2})
    assert custom.render("{{ 2 | double }}", {}) == 4
    for i in range(4200):
        t.render(f"{{{{ {i} }}}}", {})
    assert t.render("{{ 1 }}", {}) == 1
