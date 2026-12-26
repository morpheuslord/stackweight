from __future__ import annotations

import pytest

from stackweight.load.trace import FigureTooLarge, TraceNode, TraceStore


def test_add_and_get() -> None:
    store = TraceStore()
    a = store.add("users", 1000, "users")
    b = store.add("rate", 2.5, "events/s", expression="drivers.users * 2", children=[a], ref="x")
    assert (a, b) == ("n1", "n2")
    assert len(store) == 2
    node = store.get(b)
    assert node == TraceNode(
        id="n2",
        label="rate",
        value=2.5,
        unit="events/s",
        expression="drivers.users * 2",
        children=["n1"],
        ref="x",
    )
    assert list(store.to_json()) == ["n1", "n2"]


def test_children_must_exist() -> None:
    store = TraceStore()
    with pytest.raises(KeyError):
        store.add("x", 1, "u", children=["n9"])
    with pytest.raises(KeyError):
        store.get("n1")


def test_values_must_be_finite_or_none() -> None:
    store = TraceStore()
    assert store.get(store.add("unknown", None, "u")).value is None
    with pytest.raises(FigureTooLarge, match="bad is too large"):
        store.add("bad", float("inf"), "u")


def test_tree_nests_and_truncates() -> None:
    store = TraceStore()
    leaf = store.add("leaf", 1, "u")
    mid = store.add("mid", 2, "u", children=[leaf])
    top = store.add("top", 3, "u", children=[mid, leaf])
    tree = store.tree(top)
    assert tree["label"] == "top"
    assert [c["label"] for c in tree["children"]] == ["mid", "leaf"]
    assert tree["children"][0]["children"][0]["value"] == 1
    assert "truncated" not in tree
    short = store.tree(top, max_depth=1)
    assert short["children"][0]["children"] == []
    assert short["children"][0]["truncated"] is True
    assert "truncated" not in short["children"][1]
