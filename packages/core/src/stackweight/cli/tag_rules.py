"""``--require-tag``: the tags that resources must have, checked beside the limits."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Annotated, Any, Final

import typer

from stackweight.history.markdown import escape
from stackweight.models.parsed_stack import ParsedStack
from stackweight.policy.tags import TagRule, Untagged, check_tags, idle, parse_tag_rule

__all__ = ["RequireTag", "parse_tag_rules", "tell_untagged", "untagged_json", "with_tags"]

RequireTag = Annotated[
    list[str] | None,
    typer.Option(
        "--require-tag",
        help='End with exit code 5 when a resource misses a tag: "owner" for any value, '
        '"env=prod|staging" for one of these, "backup=daily for aws_db_*" for some types of '
        "resources. Labels count on Google Cloud and Kubernetes. Repeat for more.",
        metavar="RULE",
    ),
]

_SHOWN: Final = 20
"""Resources a comment names. The build prints all of them."""


def parse_tag_rules(texts: Iterable[str] | None) -> list[TagRule]:
    """Read every ``--require-tag``.

    Raises:
        TagRuleError: One of them is no rule.
    """
    return [parse_tag_rule(t) for t in texts or ()]


def tell_untagged(rules: Sequence[TagRule], stack: ParsedStack) -> bool:
    """Print every resource whose tags are not right; say whether there is one."""
    for type_ in idle(rules, stack):
        typer.echo(f"note: no type of resource that can have tags is called {type_}", err=True)
    found = check_tags(rules, stack)
    for one in found:
        typer.echo(f"tags to fix: {one.said}", err=True)
    return bool(found)


def untagged_json(found: Iterable[Untagged]) -> list[dict[str, Any]]:
    """Return the resources whose tags are not right, for the JSON answer."""
    return [
        {
            "resource": one.label,
            "address": one.address,
            "type": one.type,
            "deployment": one.deployment,
            "file": one.origin.file if one.origin is not None else None,
            "line": one.origin.line if one.origin is not None else None,
            "count": one.count,
            "problems": list(one.problems),
        }
        for one in found
    ]


def with_tags(markdown: str, rules: Sequence[TagRule], found: Sequence[Untagged]) -> str:
    """Put what became of the rules about tags right under the heading of a comment."""
    if not rules:
        return markdown
    head, _, rest = markdown.partition("\n")
    if found:
        said = ["**Tags to fix:**", "", *(f"- {escape(one.said)}" for one in found[:_SHOWN])]
        if len(found) > _SHOWN:
            said.append(f"- and {len(found) - _SHOWN} more, in the log of the build")
    else:
        said = ["Every resource has the tags it needs."]
    return "\n".join([head, "", *said, rest])
