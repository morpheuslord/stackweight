from __future__ import annotations

from datetime import UTC, datetime

from support.history import changed, shop, without

from stackweight.history.ids import stack_id
from stackweight.history.merge import LOAD, MergeSide, merge_systems
from stackweight.history.system import Part, SystemSettings, assemble, live_stack
from stackweight.models.parsed_stack import ParsedStack

AT = datetime(2026, 12, 25, tzinfo=UTC)


def system(base: ParsedStack, *more: tuple[str, ParsedStack]) -> ParsedStack:
    parts = [Part("base", "infra", base), *(Part(n, f"apps/{n}", s) for n, s in more)]
    return assemble(parts, SystemSettings(), lambda: AT)


def small(name: str) -> ParsedStack:
    """One queue, as a deployment of its own."""
    queue = next(r for r in shop().resources if r.address == "aws_sqs_queue.jobs")
    values = {**queue.attributes}
    values["name"] = values["name"].model_copy(update={"value": f"shop-{name}"})
    return shop().model_copy(
        update={
            "resources": [queue.model_copy(update={"attributes": values})],
            "edges": [],
            "unknowns": [],
            "deployments": [],
        }
    )


def test_what_one_side_changed_comes_from_that_side() -> None:
    base = system(shop(), ("photos", small("photos")))
    ours = system(shop(), ("photos", small("photos-v2")))
    theirs = system(
        changed(shop(), "aws_db_instance.primary", multi_az=False),
        ("photos", small("photos")),
        ("feed", small("feed")),
    )
    result = merge_systems(
        MergeSide(base, "a"), MergeSide(ours, "a"), MergeSide(theirs, "b"), at=AT
    )
    assert result.conflicts == []
    assert result.taken == {"base": "theirs", "photos": "ours", "feed": "theirs", LOAD: "theirs"}
    assert result.load_yaml == "b"
    assert result.stack is not None
    assert [d.name for d in result.stack.deployments] == ["base", "photos", "feed"]
    by_address = {r.address: r for r in result.stack.resources}
    assert by_address["aws_db_instance.primary"].attributes["multi_az"].value is False
    assert by_address["photos:aws_sqs_queue.jobs"].attributes["name"].value == "shop-photos-v2"
    assert by_address["feed:aws_sqs_queue.jobs"].deployment == "feed"


def test_both_sides_changing_one_deployment_is_a_conflict() -> None:
    base = system(shop())
    ours = system(changed(shop(), "aws_db_instance.primary", multi_az=False))
    theirs = system(without(shop(), "aws_instance.api[3]"))
    sides = MergeSide(base, "a"), MergeSide(ours, "b"), MergeSide(theirs, "c")
    result = merge_systems(*sides)
    assert result.stack is None
    assert [c.name for c in result.conflicts] == ["base", LOAD]
    assert result.conflicts[0].reason == "base was changed on both sides, in different ways"
    chosen = merge_systems(*sides, {"base": "theirs", LOAD: "ours"}, at=AT)
    assert chosen.stack is not None
    assert chosen.load_yaml == "b"
    assert stack_id(chosen.stack) == stack_id(theirs)


def test_removed_here_and_changed_there_is_a_conflict() -> None:
    base = system(shop(), ("photos", small("photos")))
    ours = system(shop())
    theirs = system(shop(), ("photos", small("photos-v2")))
    result = merge_systems(MergeSide(base), MergeSide(ours), MergeSide(theirs))
    assert [c.reason for c in result.conflicts] == [
        "photos was removed on our side and changed on the other"
    ]


def test_the_same_change_on_both_sides_is_no_conflict() -> None:
    both = system(without(shop(), "aws_instance.api[3]"))
    result = merge_systems(MergeSide(system(shop())), MergeSide(both), MergeSide(both), at=AT)
    assert result.conflicts == []
    assert result.stack is not None
    assert stack_id(result.stack) == stack_id(both)


def test_roles_come_along() -> None:
    parts = [Part("base", "infra", shop()), Part("try", "try", small("try"))]
    marked = assemble(parts, SystemSettings(roles={"try": "copy"}), lambda: AT)
    result = merge_systems(MergeSide(system(shop())), MergeSide(system(shop())), MergeSide(marked))
    assert result.stack is not None
    assert [d.role for d in result.stack.deployments] == ["live", "copy"]
    assert len(live_stack(result.stack).resources) == len(shop().resources)


def test_a_second_deployment_does_not_change_the_first() -> None:
    """Resources only say which deployment they are in once there are two: that is no edit."""
    alone = system(shop())
    ours = system(changed(shop(), "aws_db_instance.primary", multi_az=False))
    theirs = system(shop(), ("photos", small("photos")))
    result = merge_systems(MergeSide(alone), MergeSide(ours), MergeSide(theirs), at=AT)
    assert result.conflicts == []
    assert result.taken["base"] == "ours"
    assert result.taken["photos"] == "theirs"
