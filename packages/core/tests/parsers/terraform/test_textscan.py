import pytest

from stackweight.parsers.terraform.overrides import is_override_file
from stackweight.parsers.terraform.textscan import UnbalancedBraces, matching_brace, quote_template


def test_matching_brace_skips_strings():
    text = '${lookup(m, "}", "${x}")} tail'
    assert text[matching_brace(text, 1)] == "}"
    assert matching_brace(text, 1) == text.index(" tail") - 1


def test_matching_brace_unbalanced():
    with pytest.raises(UnbalancedBraces):
        matching_brace("${a", 1)
    with pytest.raises(UnbalancedBraces):
        matching_brace('${"abc', 1)


def test_matching_brace_passes_over_escaped_sequences_in_strings():
    text = '${"$${" == "%%{"} tail'
    assert matching_brace(text, 1) == text.index(" tail") - 1


def test_quote_template_escapes_literal_text_only():
    assert quote_template('a"b\\c\n${lookup(m, "k")}') == '"a\\"b\\\\c\n${lookup(m, "k")}"'
    assert quote_template("$${x} %%{y}") == '"$${x} %%{y}"'
    assert quote_template("${open") == '"${open"'


@pytest.mark.parametrize(
    "name,expected",
    [("override.tf", True), ("a_override.tf.json", True), ("main.tf", False), ("x.tf", False)],
)
def test_is_override_file(name, expected):
    assert is_override_file(name) is expected
