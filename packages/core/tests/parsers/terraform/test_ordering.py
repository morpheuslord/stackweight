from hypothesis import given
from hypothesis import strategies as st

from stackweight.parsers.terraform.ordering import evaluation_order, strongly_connected


def test_dependencies_come_first():
    order, cycles = evaluation_order({"a": {"b"}, "b": {"c"}, "c": set(), "d": {"zz"}})
    assert order.index("c") < order.index("b") < order.index("a")
    assert cycles == [] and "d" in order


def test_cycles_reported_and_all_nodes_ordered():
    graph = {"a": {"b"}, "b": {"a"}, "c": {"a"}, "s": {"s"}}
    order, cycles = evaluation_order(graph)
    assert cycles == [["a", "b"], ["s"]]
    assert sorted(order) == ["a", "b", "c", "s"]
    assert order.index("c") > max(order.index("a"), order.index("b"))


def test_scc():
    assert sorted(strongly_connected({"a": {"b"}, "b": {"c"}, "c": {"a"}, "d": set()})) == [
        ["a", "b", "c"],
        ["d"],
    ]


@given(
    st.dictionaries(
        st.sampled_from("abcdefgh"), st.sets(st.sampled_from("abcdefgh"), max_size=3), max_size=8
    )
)
def test_order_respects_acyclic_edges(graph):
    order, cycles = evaluation_order(graph)
    assert sorted(order) == sorted(graph)
    in_cycle = {n: i for i, c in enumerate(cycles) for n in c}
    for node, deps in graph.items():
        for dep in deps:
            if dep in graph and not (node in in_cycle and in_cycle.get(dep) == in_cycle[node]):
                assert order.index(dep) < order.index(node)
