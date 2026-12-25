from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone

from support.history import changed, shop

from stackweight.history.ids import content_id, short_id, stack_id

AT = datetime(2026, 12, 25, 9, 20, tzinfo=UTC)


def _id(stack=None, load="version: 1", parents=(), message="First", author="cj", at=AT) -> str:
    return content_id(stack or shop(), load, parents, message, author, at)


def test_the_same_content_has_the_same_id() -> None:
    assert _id() == _id()
    assert len(_id()) == 64
    assert short_id(_id()) == _id()[:7]


def test_every_part_of_a_version_changes_its_id() -> None:
    stack = changed(shop(), "aws_db_instance.primary", instance_class="db.t3.large")
    others = [
        _id(stack=stack),
        _id(load=None),
        _id(parents=["a" * 64]),
        _id(message="Second"),
        _id(author="dev"),
        _id(at=AT + timedelta(seconds=1)),
    ]
    assert len({_id(), *others}) == 7


def test_the_order_of_parents_counts() -> None:
    assert _id(parents=["a", "b"]) != _id(parents=["b", "a"])


def test_when_and_with_what_a_stack_was_read_is_not_content() -> None:
    again = shop().model_copy(
        update={
            "created_at": AT,
            "tool_version": "9.9.9",
            "resources": list(reversed(shop().resources)),
            "edges": list(reversed(shop().edges)),
        }
    )
    assert stack_id(again) == stack_id(shop())
    assert _id(stack=again) == _id()


def test_the_time_zone_a_time_is_written_in_is_not_content() -> None:
    india = AT.astimezone(timezone(timedelta(hours=5, minutes=30)))
    assert _id(at=india) == _id()
    assert _id(at=AT.replace(tzinfo=None)) == _id()
