"""A comparison as a comment on a pull request."""

from __future__ import annotations

import html
import re

import pytest
from support.history import changed, shop, shop_load, version

from stackweight.history.explain import explain
from stackweight.history.markdown import change_markdown, escape
from stackweight.history.model import Change


@pytest.fixture(scope="module")
def change() -> Change:
    before = version(shop(), shop_load())
    stack = changed(shop(), "aws_instance.api[0]", instance_type="c6i.large")
    return explain(before, version(stack, shop_load(daily_active_users=60000)))


def test_it_says_what_why_and_what_breaks_first(change: Change) -> None:
    text = change_markdown(change, title="Shop")
    assert text.startswith("### Shop: $")
    assert "| A month | What | Why | Deployment |" in text
    assert "daily\\_active\\_users: 50,000 to 60,000" in text
    assert "Would break first: " in text
    assert text.count("<details>") == text.count("</details>")
    assert len(text) < 6000


def test_the_rows_add_up_to_the_difference_as_shown(change: Change) -> None:
    assert sum(s.usd for s in change.steps if s.usd is not None) == change.delta_usd


def test_nothing_changed() -> None:
    same = version(shop())
    text = change_markdown(explain(same, same))
    assert "no change" in text
    assert "| A month" not in text


@pytest.mark.parametrize(
    ("name", "never"),
    [
        ("@everyone look", "@everyone"),
        ("[click](https://example.com)", "[click]"),
        ("https://example.com", "https://"),
        ("www.example.com", "www."),
        ("<img src=x onerror=alert(1)>", "<img"),
        ("a | b", " | "),
        ("one\n\n# two", "\n"),
        ("`code`", " `code`"),
        ("x" * 5000, "x" * 400),
        ("&#64;all", "&#64;all"),
        ("safe\u202egnp.exe", "\u202e"),
        ("/close", "/close"),
    ],
)
def test_a_name_in_the_code_cannot_change_the_comment(name: str, never: str) -> None:
    assert never not in escape(name).replace("\\|", "")


def shown(text: str) -> str:
    """Return what is on the page: signs written as numbers, and escaped ones, are signs again."""
    return html.unescape(re.sub(r"\\([\\`*_\[\]#|~>])", r"\1", text))


@pytest.mark.parametrize(
    ("name", "found"),
    [
        ("ask @octocat", r"@\w"),
        ("mail me@example.com", r"@\w"),
        ("see #123 and owner/repo#4", r"#\d"),
        ("see !45", r"!\d"),
        ("at https://example.com/x", r"\w+://"),
        ("at www.example.com", r"www\."),
    ],
)
def test_nothing_is_found_in_the_finished_page_either(name: str, found: str) -> None:
    assert re.search(found, name)
    page = shown(escape(name))
    assert not re.search(found, page)
    assert page.replace("\u2060", "") == name
