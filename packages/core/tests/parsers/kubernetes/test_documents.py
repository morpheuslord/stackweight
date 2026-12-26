"""Reading streams of documents: real manifests, broken ones and hostile ones."""

from __future__ import annotations

import time

import pytest

from stackweight.parsers.kubernetes.documents import read_documents
from stackweight.parsers.kubernetes.objects import objects_in


def test_each_document_knows_its_line() -> None:
    text = "# head\nkind: A\n---\n\nkind: B\n...\n---\nkind: C\n"
    found = read_documents(text)
    assert [(d.data["kind"], d.data.line) for d in found] == [("A", 2), ("B", 5), ("C", 8)]


def test_values_are_read_as_kubernetes_reads_them() -> None:
    text = 'a: on\nb: 0o17\nc: "8080"\nd: 1e3\ne: 22:22\nf: ~\ng: 2024-01-01\nh: 010\n'
    data = read_documents(text)[0].data
    assert data["c"] == "8080"
    assert data["e"] == "22:22"
    assert data["f"] is None
    assert data["g"] == "2024-01-01"
    assert data["d"] == 1000.0


def test_merge_keys_and_anchors() -> None:
    text = "base: &b {cpu: 1, memory: 2Gi}\nweb:\n  <<: *b\n  cpu: 2\n"
    assert read_documents(text)[0].data["web"] == {"cpu": 2, "memory": "2Gi"}


def test_broken_document_costs_only_itself() -> None:
    text = "kind: A\n---\nb: [\n---\nkind: C\n"
    found = read_documents(text)
    assert [d.data["kind"] for d in found if d.problem is None] == ["A", "C"]
    broken = [d for d in found if d.problem is not None]
    assert len(broken) == 1
    assert broken[0].line == 2  # where the document starts
    assert "line 4" in (broken[0].problem or "")


def test_tags_that_make_objects_are_refused() -> None:
    found = read_documents('a: !!python/object/apply:os.system ["true"]\n')
    assert found[0].problem is not None


@pytest.mark.no_cover
def test_alias_bomb_is_stopped() -> None:
    lines = ["a0: &a0 [x, x, x, x, x, x, x, x, x, x]"]
    for i in range(1, 12):
        lines.append(f"a{i}: &a{i} [{', '.join([f'*a{i - 1}'] * 10)}]")
    start = time.process_time()
    found = read_documents("\n".join(lines) + "\n---\nkind: B\n")
    assert time.process_time() - start < 5
    assert found[-1].data == {"kind": "B"}


def test_alias_to_itself_is_refused() -> None:
    assert read_documents("a: &x [*x]\n")[0].problem is not None


def test_deep_nesting_is_refused() -> None:
    found = read_documents("a: " + "[" * 5000 + "]" * 5000)
    assert found[0].problem is not None


def test_objects_without_a_name_are_reported_with_their_line() -> None:
    text = "apiVersion: v1\nkind: Pod\n---\napiVersion: v1\nkind: Pod\nmetadata: {name: a}\n"
    found = objects_in(text, "pods.yaml")
    assert [o.name for o in found.objects] == ["a"]
    (warning,) = found.warnings
    assert "metadata.name" in warning.message
    assert warning.origin is not None
    assert (warning.origin.file, warning.origin.line) == ("pods.yaml", 1)


def test_only_the_installers_own_group_goes_without_a_name() -> None:
    own = "apiVersion: kubeadm.k8s.io/v1beta4\nkind: ClusterConfiguration\n"
    (found,) = objects_in(own, "f.yaml").objects
    assert (found.name, found.namespace) == ("clusterconfiguration", "")
    for group in ("kubeadm.k8s.io.example.com", "example.com/kubeadm.k8s.io", "notkubeadm.k8s.io"):
        text = own.replace("kubeadm.k8s.io", group)
        assert not objects_in(text, "f.yaml").objects


def test_lists_hold_objects() -> None:
    text = (
        "apiVersion: v1\nkind: List\nitems:\n"
        "- {apiVersion: v1, kind: Pod, metadata: {name: a}}\n"
        "- apiVersion: v1\n  kind: PodList\n  items:\n"
        "  - {apiVersion: v1, kind: Pod, metadata: {name: b, namespace: x}}\n"
    )
    found = objects_in(text, "f.yaml").objects
    assert [(o.namespace, o.name, o.origin.line) for o in found] == [
        ("default", "a", 4),
        ("x", "b", 8),
    ]


def test_hostile_shapes_never_raise() -> None:
    for text in (
        "\x00",
        "kind: [1]\napiVersion: {a: b}\n",
        "- - - 1\n",
        "apiVersion: v1\nkind: List\nitems: {a: 1}\n",
        "? [a, b]\n: 1\n",
        "apiVersion: apps/v1\nkind: Deployment\nmetadata: []\nspec: 3\n",
        "%YAML 9.9\n---\na: 1\n",
        "\ufeffapiVersion: v1\nkind: Pod\nmetadata: {name: a}\n",
        "{" * 200,
    ):
        objects_in(text, "f.yaml")


def test_an_escape_for_no_character_costs_only_its_document() -> None:
    text = 'a: 1\n---\nb: "%s"\n---\nc: 3\n'
    for escape in (r"\U00110000", r"\uD800"):
        first, second, third = read_documents(text % escape)
        assert (first.data, second.data, third.data) == ({"a": 1}, None, {"c": 3})
        assert second.problem is not None
        assert "escape" in second.problem
        assert "line 3" in second.problem
    assert read_documents(r'{"a": "\uD83D\uDE00"}')[0].data == {"a": "\U0001f600"}
