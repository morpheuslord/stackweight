"""Sandboxed templating: native values, filters, unknowns and the sandbox limits."""

import time

import pytest

from stackweight.models.values import Unknown
from stackweight.parsers.ansible import templating
from stackweight.parsers.ansible.templating import (
    OMIT,
    TaskResult,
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
        ("{% if x %}{{ [1, 2] }}{% else %}{{ [3] }}{% endif %}", [1, 2]),
        ("{% set z = [1] + [2] %}{{ z }}", [1, 2]),
        ("{{ [1, 2] }}\n", [1, 2]),
        ("{{ 'a' }}\n", "a\n"),
        ("{% if x %}\n{{ 1 }} b\n{% endif %}\nc\n\n", "1 b\nc\n\n"),
        ("{% set z %}{{ 1 }}{{ 2 }}{% endset %}{{ z }}", "12"),
        ("a{{ None }}b", "ab"),
        ("{% for i in ['a-b'] %}{{ i.replace('-', '.') }}{{ '-'.join('c') }}{% endfor %}", "a.bc"),
        ("{{ {'a': 2000000}.get('a', 3000000) }}", 2000000),
        ("{{ 'y' | bool }}", False),
        ("{{ [1, 2] | product(['a', 'b']) }}", [[1, "a"], [1, "b"], [2, "a"], [2, "b"]]),
        ("{{ ['a', 'b'] | product(repeat=2) | map('join') }}", ["aa", "ab", "ba", "bb"]),
        ("{{ [1, 2, 3] | combinations(2) }}", [[1, 2], [1, 3], [2, 3]]),
        ("{{ [1, 2] | permutations }}", [[1, 2], [2, 1]]),
        ("{{ [1, 2] | zip_longest([3], fillvalue=0) }}", [[1, 3], [2, 0]]),
        ("{{ [{'n': 1, 'd': [5, 6]}] | subelements('d') | map('last') }}", [5, 6]),
        ("{{ [{'n': 1}] | subelements('d.e', skip_missing=True) }}", []),
        ("{{ {'a': {'d': [1]}} | subelements(['d']) }}", [[{"d": [1]}, 1]]),
        ("{{ [0, 2] | map('extract', ['x', 'y', 'z']) }}", ["x", "z"]),
        ("{{ 'a' | extract({'a': {'b': [7]}}, ['b', 0]) }}", 7),
        ("{{ [{'n': 'a', 'v': 1}] | rekey_on_member('n') }}", {"a": {"n": "a", "v": 1}}),
        ("{{ '1.5 GB' | human_to_bytes }}{{ '2' | human_to_bytes('K') }}", "16106127362048"),
        ("{{ '%s-%02d' | format('a', 1) }}", "a-01"),
        ("{{ 'a1b2' | regex_findall('[a-z](\\\\d)') }}", ["1", "2"]),
        ("{{ 'a.b' | regex_escape }}", "a\\.b"),
        ("{{ 8 | log(2) }}{{ 100 | log(10) }}{{ 2 | pow(3) }}{{ 9 | root }}", "3.02.08.03.0"),
        ("{{ 'ab' | b64encode }}{{ 'YWI=' | b64decode }}", "YWI=ab"),
        ("{{ ['a', 'b.yml'] | path_join | splitext }}", ["a/b", ".yml"]),
        ("{{ [1, 2, 3] | batch(2) }}", [[1, 2], [3]]),
        ("{{ [{'z': 'a'}, {'z': 'b'}, {'z': 'a'}] | groupby('z') | map('first') }}", ["a", "b"]),
        ("{{ {'l': [1, 2]} | combine({'l': [2]}, list_merge='append_rp') }}", {"l": [1, 2]}),
        ("{{ {'l': [1, 2]} | combine({'l': [2]}, list_merge='prepend_rp') }}", {"l": [2, 1]}),
        ("{{ 'a' | ansible.builtin.ternary('b', 'c') | ansible.builtin.upper }}", "B"),
        ("{{ 'eu-west-1' is match('eu-') and 'eu-west-1' is not match('west') }}", True),
        ("{{ 'eu-west-1' is search('WEST', ignorecase=True) }}", True),
        ("{{ 'a' is regex('A', ignorecase=True, match_type='fullmatch') }}", True),
        ("{{ '1.10' is version('1.9', '>=') }}{{ '2.0b1' is version('2.0', 'lt') }}", "TrueFalse"),
        ("{{ '1.10.0' is ansible.builtin.version('1.9.9', 'gt', strict=True) }}", True),
        ("{{ [1] is subset([1, 2]) and [1, 2] is superset([2]) }}", True),
        ("{{ [{'z': [1]}, {'z': [2]}] | selectattr('z', 'contains', 2) }}", [{"z": [2]}]),
        ("{{ ['web1', 'db1'] | select('match', '^web') }}", ["web1"]),
        ("{{ [true, false] is any }}{{ [true, false] is all }}", "TrueFalse"),
        ("{{ 'no' is truthy(convert_bool=True) }}{{ 'no' is falsy }}", "FalseFalse"),
    ],
)
def test_filters_and_expressions(t: Templar, source: str, expected: object) -> None:
    assert t.render(source, {"x": True}) == expected


def test_an_unknown_part_makes_text_unknown(t: Templar) -> None:
    held = {"l": [1, Unknown.of("b"), Unknown.of("a")]}
    assert reasons(t.render("all of {{ l }}", held)) == {"a", "b"}
    assert t.render("{% if true %}{{ l }}{% endif %}", held) == held["l"]


def test_what_filters_and_tests_refuse(t: Templar) -> None:
    huge = "{{ range(9000) | product(range(9000)) | length }}"
    assert "result larger than" in str(reasons(t.render(huge, {})))
    assert "result larger than" in str(reasons(t.render("{{ range(99) | permutations }}", {})))
    assert "format width" in str(reasons(t.render("{{ '%999999d' | format(1) }}", {})))
    for source in (
        "{{ [{'n': 1}] | subelements('d') }}",
        "{{ 1 | subelements('d') }}",
        "{{ [{'d': 1}] | subelements('d') }}",
        "{{ [{'n': 1}, {'n': 1}] | rekey_on_member('n') }}",
        "{{ 'big' | human_to_bytes }}",
        "{{ '1.0rc1' is version('1.0', '>', strict=True) }}",
        "{{ '1.1' is version('1.x', '<') }}",
    ):
        assert isinstance(t.render(source, {}), Unknown), source
    slow = {"text": "a" * 40}
    for source in ("{{ text is match('(a|aa)+b') }}", "{{ text | regex_findall('(a|aa)+b') }}"):
        assert "took too long" in str(reasons(t.render(source, slow))), source


def test_a_registered_result_is_taken_to_have_gone_well(t: Templar) -> None:
    made = {"made": Unknown.of("known after apply: x")}
    assert t.evaluate("made is succeeded and made is not failed", made) is True
    assert reasons(t.evaluate("made is changed", made)) == {"known after apply: x"}
    assert reasons(t.evaluate("other is failed", made)) == {"undefined variable: other"}


def test_what_is_known_of_the_results_of_a_loop(t: Templar) -> None:
    after = "known after apply: "
    made = [
        TaskResult(frozenset({after + "a"}), known={"item": {"zone": "a"}}),
        TaskResult(frozenset({"skipped"}), known={"item": {"zone": "b"}, "skipped": True}),
        TaskResult(frozenset({after + "c"}), known={"item": {"zone": "c"}}),
    ]
    scope = {"made": {"results": made}, "one": made[0], "other": ["x"]}
    ran = "made.results | rejectattr('skipped', 'defined')"

    def ids(source: str) -> list[object]:
        value = t.render("{{ " + source + " }}", scope)
        assert isinstance(value, list)
        return [sorted(v.reasons) if isinstance(v, Unknown) else v for v in value]

    assert ids(f"{ran} | map(attribute='subnet.id')") == [[after + "a"], [after + "c"]]
    assert ids(f"{ran} | map(attribute='subnet.id') | list + other") == [
        [after + "a"],
        [after + "c"],
        "x",
    ]
    assert ids("made.results | selectattr('item.zone', 'equalto', 'c')") == [[after + "c"]]
    assert ids("made.results | reject('skipped') | map(attribute='item.zone')") == ["a", "c"]
    by_zone = "dict(['a', 'c'] | zip(" + ran + " | map(attribute='id')))"
    got = t.render("{{ " + by_zone + " }}", scope)
    assert isinstance(got, dict) and reasons(got["c"]) == {after + "c"}
    merged = t.render("{{ {} | combine({one.item.zone: one.subnet.id}) }}", scope)
    assert isinstance(merged, dict) and reasons(merged["a"]) == {after + "a"}
    joined = t.render("{{ " + ran + " | map(attribute='id') | join(',') }}", scope)
    assert reasons(joined) == {after + "a", after + "c"}
    assert t.evaluate("made.results[1] is skipped and one is not skipped", scope) is True
    assert t.evaluate("made.results[1] is changed", scope) is False
    assert t.evaluate("{'changed': True} is changed and {} is not skipped", {}) is True
    assert reasons(t.evaluate("{} is changed", {})) == {"known when the task runs: changed"}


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
