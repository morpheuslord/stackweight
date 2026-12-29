"""Tags that resources must have: ``owner``, ``env=prod|staging`` or ``backup=daily for aws_db_*``.

A rule names a tag, the values it may have when only some are right, and the types of resources
it is for when it is not for all. It is held against every resource of the code that can carry
tags. On Google Cloud and Kubernetes, labels are the tags. What a provider block puts on
everything (``default_tags``, ``default_labels``) counts as the resource's own.

A tag that cannot be read does not count as right, so a build does not pass because a value is
missing. Only a rule without values takes a tag whose value is not known yet: it is there.
"""

from __future__ import annotations

import functools
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from fnmatch import fnmatchcase
from importlib import resources
from typing import Final

from stackweight.errors import StackweightError
from stackweight.history.plain import join
from stackweight.history.words import labels_of
from stackweight.models.parsed_stack import ParsedStack
from stackweight.models.resource import Resource
from stackweight.models.values import AttrValue, JSONValue, Origin

__all__ = ["TagRule", "TagRuleError", "Untagged", "check_tags", "idle", "parse_tag_rule"]

_FOR: Final = re.compile(r"\s+for\s+([a-z0-9_*,\s]+)$")
_TYPE: Final = re.compile(r"[a-z0-9_*]+")
_INDEX: Final = re.compile(r"\[[^\[\]]*\]$")
_LONGEST_KEY: Final = 512
"""Characters of a tag's name on Azure, which takes the longest."""
_ANY_CASE: Final = frozenset({"azure", "gcp"})
"""Azure takes ``Owner`` for ``owner``, and Google Cloud has no capitals in a label."""
_WHERE: Final[Mapping[str, tuple[str, str | None]]] = {
    "aws": ("tags", "tags_all"),
    "azure": ("tags", None),
    "gcp": ("labels", "effective_labels"),
}
"""The argument each cloud's tags are in, and the one with the provider's own put to them."""
_WITHOUT_DEFAULTS: Final = "aws_autoscaling_group"
"""It gets no ``default_tags``. CloudFormation and Ansible have its tags where all others are."""
_NO_OBJECTS: Final = frozenset({"helm_release", "kubectl_manifest", "kubernetes_cluster"})
_NOT_IN_TEMPLATES: Final = frozenset(
    {
        *("aws_config_config_rule", "aws_elastic_beanstalk_application"),
        *("aws_glue_catalog_database", "aws_iam_instance_profile", "aws_iam_policy"),
        *("aws_kinesis_analytics_application", "aws_waf_web_acl", "aws_wafregional_web_acl"),
    }
)
"""Types whose tags CloudFormation has no property for."""
_ONE_TASK_MAKES_SEVERAL: Final = frozenset({"ansible", "cloudformation", "cdk"})
"""Frameworks where one task, or one resource of SAM, makes others that take no tags."""
_REASON: Final = 80


class TagRuleError(StackweightError):
    """A rule about tags cannot be read."""

    exit_code = 2


@dataclass(frozen=True, slots=True)
class TagRule:
    """One tag that resources must have.

    Attributes:
        text: The rule as it was given.
        key: The tag's name.
        values: The values it may have, where ``*`` stands for anything; empty takes any value.
        types: The types of resources it is for, with ``*`` too; empty is every one.
    """

    text: str
    key: str
    values: tuple[str, ...] = ()
    types: tuple[str, ...] = ()

    def covers(self, type_: str) -> bool:
        """Whether the rule is for resources of a type."""
        return not self.types or any(fnmatchcase(type_, t) for t in self.types)


@dataclass(frozen=True, slots=True)
class Untagged:
    """A resource whose tags are not right, or several made by the same lines.

    Attributes:
        label: Its short name.
        address: Its address; the first one's when there are several.
        type: Its type.
        problems: What is wrong, such as ``no owner tag``.
        count: How many there are.
        deployment: The deployment it is in, when the system has several.
        origin: The file and line it is written at.
    """

    label: str
    address: str
    type: str
    problems: tuple[str, ...]
    count: int = 1
    deployment: str | None = None
    origin: Origin | None = None

    @property
    def said(self) -> str:
        """The resource, where it is and what is wrong with it, on one line."""
        name = self.label if self.count == 1 else f"{self.label} and {self.count - 1} more like it"
        place = ""
        if self.origin is not None:
            line = f":{self.origin.line}" if self.origin.line is not None else ""
            place = f" ({self.origin.file}{line})"
        return f"{name}{place}: {', '.join(self.problems)}"


def parse_tag_rule(text: str) -> TagRule:
    """Read one rule.

    Raises:
        TagRuleError: It is not written like one.
    """
    rest = text.strip()
    types: tuple[str, ...] = ()
    scope = _FOR.search(rest)
    if scope is not None:
        types = tuple(t for t in re.split(r"[\s,]+", scope[1]) if t)
        rest = rest[: scope.start()]
    key, equals, given = rest.partition("=")
    key, values = key.strip(), tuple(v.strip() for v in given.split("|"))
    fine = 0 < len(key) <= _LONGEST_KEY and "|" not in key and (not equals or all(values))
    if not fine or key == "for" or key.startswith("for ") or key.endswith(" for"):
        msg = (
            f'{text!r} is not a rule about a tag; write "owner", "env=prod|staging" or '
            '"backup=daily for aws_db_*"'
        )
        raise TagRuleError(msg)
    return TagRule(text.strip(), key, values if equals else (), types)


@functools.cache
def _taggable() -> Mapping[str, str]:
    """Return the types that can have tags, each with the argument they are in."""
    text = resources.files(__package__).joinpath("taggable.txt").read_text(encoding="utf-8")
    rows = (line.split() for line in text.splitlines() if not line.startswith("#"))
    return {row[0]: row[1] if len(row) > 1 else "" for row in rows}


@dataclass(slots=True)
class _Found:
    """The tags of a resource, as far as they are known."""

    values: dict[str, JSONValue] = field(default_factory=dict)
    not_known: dict[str, str] = field(default_factory=dict)
    """Tags that are there, with why their value is not known."""
    hidden: str | None = None
    """Why there may be more tags than these."""
    labels: bool = False
    """People call them labels here."""

    def add(self, value: AttrValue | None, path: Sequence[str] = ()) -> None:
        """Take in an argument, or what is at ``path`` inside it."""
        if value is None:
            return
        reason = value.reason or "" if value.is_unknown else None
        inner = value.value
        for step in path:
            inner = inner[0] if isinstance(inner, list) and inner else inner
            if not isinstance(inner, dict) or step not in inner:
                inner = {} if reason is None else None
                break
            inner = inner[step]
        pairs = _pairs(inner)
        if pairs is None:
            if reason is not None:
                self.hidden = reason
            return
        for key, one in pairs.items():
            if reason is not None and (one is None or (isinstance(one, str) and "${" in one)):
                self.not_known[key] = reason
                self.values.pop(key, None)
            elif one is not None:
                self.values[key] = one
                self.not_known.pop(key, None)


def _pairs(value: JSONValue) -> dict[str, JSONValue] | None:
    """Return tags as a map, from one or from a list of keys and values; ``None`` when neither."""
    if isinstance(value, dict):
        return value
    if not isinstance(value, list):
        return None
    out: dict[str, JSONValue] = {}
    for item in value:
        if not isinstance(item, dict):
            return None
        key = item.get("key")
        out |= {key: item.get("value")} if isinstance(key, str) and "value" in item else item
    return out


def _tags_of(resource: Resource) -> _Found | None:
    """Return the tags of a resource, or ``None`` when it can have none."""
    if resource.mode == "data" or resource.derived_from is not None:
        return None
    found = _Found(labels=resource.provider in ("gcp", "kubernetes"))
    given = resource.attributes
    if resource.provider == "kubernetes":
        if resource.type in _NO_OBJECTS:
            return None
        found.add(given.get("metadata"), ("labels",))
        found.add(given.get("tags"))
        return found
    if resource.provider not in _WHERE:
        return None
    usual, everything = _WHERE[resource.provider]
    place = _taggable().get(resource.type)
    if place is None and (usual not in given or not isinstance(given[usual].value, dict)):
        return None
    if everything is not None and resource.type != _WITHOUT_DEFAULTS:
        found.add(given.get(everything))
    if place:
        argument, *path = place.split(".")
        found.add(given.get(argument), path)
    if not place or resource.type == _WITHOUT_DEFAULTS:
        found.add(given.get(usual))
    return found


def _problem(rule: TagRule, tags: _Found, *, any_case: bool) -> str | None:
    """Return what is wrong with one tag of a resource, or ``None`` when it is right."""
    names = [*tags.values, *tags.not_known]
    key = rule.key if rule.key in names else None
    other = next((n for n in names if n.lower() == rule.key.lower()), None)
    if key is None and any_case:
        key = other
    if key is None:
        if tags.hidden is not None:
            return f"its tags are not known: {_short(tags.hidden)}"
        word = "label" if tags.labels else "tag"
        return f"no {rule.key} {word}" if other is None else f"{other} instead of {rule.key}"
    if key in tags.not_known:
        return f"{key} is not known: {_short(tags.not_known[key])}" if rule.values else None
    value = tags.values[key]
    text = str(value).lower() if isinstance(value, bool) else str(value)
    if not text.strip():
        return f"{key} is empty"
    if not rule.values or any(fnmatchcase(text, v) for v in rule.values):
        return None
    return f"{key} is {_short(text)}, not {join(rule.values).replace(' and ', ' or ')}"


def _short(text: str) -> str:
    return text if len(text) <= _REASON else f"{text[: _REASON - 3]}..."


class _Written:
    """Which resources a person can give tags to where they are written."""

    def __init__(self, stack: ParsedStack) -> None:
        kinds: dict[str | None, str] = {d.name: d.framework for d in stack.deployments}
        if len(kinds) == 1:
            kinds[None] = next(iter(kinds.values()))
        self._kinds = kinds
        self._places: dict[tuple[str | None, str, int | None], list[Resource]] = {}
        for resource in stack.resources:
            if self._kind(resource) in _ONE_TASK_MAKES_SEVERAL and resource.source_ref is not None:
                self._places.setdefault(self._place(resource), []).append(resource)

    def _kind(self, resource: Resource) -> str:
        return self._kinds.get(resource.deployment, "")

    @staticmethod
    def _place(resource: Resource) -> tuple[str | None, str, int | None]:
        at = resource.source_ref
        return resource.deployment, at.file if at else "", at.line if at else None

    def here(self, resource: Resource) -> bool:
        """Whether tags for the resource go where it is written.

        A listener that the task of a load balancer makes has none of its own: the task's tags
        are the load balancer's.
        """
        if "tags" in resource.attributes or "labels" in resource.attributes:
            return True
        kind = self._kind(resource)
        if kind in ("cloudformation", "cdk") and resource.type in _NOT_IN_TEMPLATES:
            return False
        together = self._places.get(self._place(resource), [])
        first = min(
            (r for r in together if resource.name.startswith(r.name)),
            key=lambda r: (len(r.name), "tags" not in r.attributes, r.type),
            default=resource,
        )
        return first.type == resource.type and first.name == resource.name


def check_tags(rules: Sequence[TagRule], stack: ParsedStack) -> list[Untagged]:
    """Return the resources of a system whose tags are not as the rules want them.

    Resources of one block of code with the same thing wrong are one entry.
    """
    if not rules:
        return []
    wrong: dict[tuple[str | None, str, tuple[str, ...]], list[Resource]] = {}
    written = _Written(stack)
    for resource in stack.resources:
        mine = [r for r in rules if r.covers(resource.type)]
        tags = _tags_of(resource) if mine else None
        if tags is None or not written.here(resource):
            continue
        any_case = resource.provider in _ANY_CASE
        problems = [p for r in mine if (p := _problem(r, tags, any_case=any_case)) is not None]
        if problems:
            block = _INDEX.sub("", resource.address)
            key = (resource.deployment, block, tuple(dict.fromkeys(problems)))
            wrong.setdefault(key, []).append(resource)
    labels = labels_of(stack.resources) if wrong else {}
    return [
        Untagged(
            label=labels[same[0].address],
            address=same[0].address,
            type=same[0].type,
            problems=problems,
            count=len(same),
            deployment=deployment,
            origin=same[0].source_ref,
        )
        for (deployment, _, problems), same in wrong.items()
    ]


def idle(rules: Iterable[TagRule], stack: ParsedStack) -> list[str]:
    """Return the types in rules that fit no resource here and none that can have tags.

    That is a typing mistake more often than not, and the rule would never say anything.
    """
    known = {r.type for r in stack.resources} | set(_taggable())
    return [
        t
        for t in dict.fromkeys(t for r in rules for t in r.types)
        if not t.startswith("kubernetes_") and not any(fnmatchcase(k, t) for k in known)
    ]
