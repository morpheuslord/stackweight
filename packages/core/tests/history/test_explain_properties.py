"""Random edits on a whole shop: the steps add up, whatever was edited and in what order."""

from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal

from hypothesis import HealthCheck, Phase, given, settings
from hypothesis import strategies as st
from support.history import (
    BASELINE,
    assert_adds_up,
    changed,
    renamed,
    shop,
    shop_evaluator,
    shop_load,
    version,
    without,
)

from stackweight.history.explain import explain
from stackweight.history.measure import Meter
from stackweight.models.graph import Edge
from stackweight.models.parsed_stack import ParsedStack

type Edit = Callable[[ParsedStack], ParsedStack]

_SETTINGS = settings(
    max_examples=8,
    deadline=None,
    suppress_health_check=[HealthCheck.too_slow],
    derandomize=True,
    phases=[Phase.generate],
    report_multiple_bugs=False,
)
_ADDRESSES = sorted(r.address for r in shop().resources)
_INSTANCES = [a for a in _ADDRESSES if a.startswith("aws_instance")]


def _another(address: str, index: int) -> Edit:
    """Add one more instance like ``address``, connected to the same things."""

    def edit(stack: ParsedStack) -> ParsedStack:
        found = [r for r in stack.resources if r.address == address]
        if not found:
            return stack
        name = f"{address.partition('[')[0]}[{index}]"
        edges = [e for e in stack.edges if e.source == address]
        return stack.model_copy(
            update={
                "resources": [*stack.resources, found[0].model_copy(update={"address": name})],
                "edges": [
                    *stack.edges,
                    *(Edge(source=name, target=e.target, kind=e.kind, attribute=e.attribute)
                      for e in edges),
                ],
            }
        )  # fmt: skip

    return edit


_EDITS: st.SearchStrategy[Edit] = st.one_of(
    st.sampled_from(_ADDRESSES).map(lambda a: lambda s: without(s, a)),
    st.sampled_from(["m6i.large", "c6i.large"]).flatmap(
        lambda size: st.sampled_from(_INSTANCES).map(
            lambda a: lambda s: changed(s, a, instance_type=size)
        )
    ),
    st.integers(1, 400).map(
        lambda n: lambda s: changed(s, "aws_cloudwatch_log_group.api", retention_in_days=n)
    ),
    st.integers(20, 2000).map(
        lambda n: lambda s: changed(s, "aws_db_instance.primary", allocated_storage=n)
    ),
    st.booleans().map(lambda on: lambda s: changed(s, "aws_db_instance.primary", multi_az=on)),
    st.tuples(st.sampled_from(_INSTANCES), st.integers(10, 12)).map(lambda t: _another(*t)),
    st.sampled_from(["aws_sqs_queue.jobs", "aws_lb.edge", "aws_nat_gateway.nat"]).map(
        lambda a: lambda s: renamed(s, {a: f"module.moved.{a}"})
    ),
)


def _edited(edits: list[Edit]) -> ParsedStack:
    stack = shop()
    for edit in edits:
        stack = edit(stack)
    unique = {r.address: r for r in stack.resources}
    return stack.model_copy(update={"resources": list(unique.values())})


_VERSIONS = st.lists(_EDITS, max_size=6).map(_edited)


@_SETTINGS
@given(before=_VERSIONS, after=_VERSIONS, users=st.sampled_from(["50000", "61000"]))
def test_steps_always_add_up(before: ParsedStack, after: ParsedStack, users: str) -> None:
    one, two = version(before, shop_load()), version(after, shop_load(daily_active_users=users))
    there = explain(one, two)
    assert_adds_up(there)
    assert there.before.total_usd == _total(before, "50000")
    assert there.after.total_usd == _total(after, users)
    back = explain(two, one)
    assert_adds_up(back)
    assert back.delta_usd == -there.delta_usd
    assert explain(two, two).steps == []


@_SETTINGS
@given(before=_VERSIONS, after=_VERSIONS)
def test_backwards_is_the_same_with_the_other_sign(before: ParsedStack, after: ParsedStack) -> None:
    one, two = version(before, shop_load()), version(after, shop_load())
    there, back = explain(one, two), explain(two, one)
    assert sorted(s.usd for s in there.steps if s.usd is not None) == sorted(
        -s.usd for s in back.steps if s.usd is not None
    )


@_SETTINGS
@given(stacks=st.lists(_VERSIONS, min_size=2, max_size=4))
def test_keeping_priced_parts_changes_nothing(stacks: list[ParsedStack]) -> None:
    """What a meter keeps between systems gives the costs a fresh one works out."""
    meter = Meter(shop_evaluator())
    for stack in stacks:
        kept = meter.measure(stack, BASELINE, shop_load())
        fresh = Meter(shop_evaluator(), keep=False).measure(stack, BASELINE, shop_load())
        assert kept.lines == fresh.lines
        assert kept.total == fresh.total
        assert kept.limits == fresh.limits


def _total(stack: ParsedStack, users: str) -> Decimal:
    load = shop_load(daily_active_users=users)
    found = shop_evaluator().evaluate(stack, BASELINE, load, with_sweep=False)
    return found.estimate.totals.total_usd
