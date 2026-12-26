"""The resources of a deployment as a flat list, ready to be mapped."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Final

from stackweight.models.parsed_stack import UnknownRecord
from stackweight.parsers.azure.blanks import Blank, EvalError
from stackweight.parsers.azure.deployment import Deployment
from stackweight.parsers.azure.engine import Trace
from stackweight.parsers.azure.evaluator import MISSING, get_member
from stackweight.parsers.azure.identity import child_id
from stackweight.parsers.azure.instances import Instance, Runtime, nested_deployment

__all__ = ["Collected", "Item", "collect", "read"]

_UNFIT: Final = re.compile(r"[{}\[\]\s\"'#*]+")


def read(body: Mapping[str, Any], name: str) -> Any:  # noqa: ANN401
    """Return a property, whatever the case of its name as Azure does, or ``None``."""
    value = get_member(body, name)
    return None if value is MISSING else value


@dataclass(slots=True, eq=False)
class Item:
    """One resource with every property evaluated.

    Attributes:
        id: Its resource id, blanks as tokens.
        type: Its type, as written.
        name: Its full name (``parent/child``), blanks as tokens.
        key: What its address ends with.
        prefix: The modules around it, for the address.
        body: Its properties.
        traces: The root parameters behind each written value, by path.
        file: The file it is declared in.
        line: The line it starts on.
        deployment: The deployment it belongs to.
        parent: The id of its parent resource, or of the resource it extends.
        conditional: Whether an undecided condition may leave it out.
        existing: Whether it only refers to a resource made elsewhere.
        count: What the number of its copies depends on, when it stands for all of them.
        extra: Facts worked out for the mapping, read as ``_.name``.
    """

    id: str
    type: str
    name: str
    key: str
    prefix: str
    body: dict[str, Any]
    traces: dict[str, Trace]
    file: str
    line: int
    deployment: Deployment
    parent: str | None = None
    conditional: bool = False
    existing: bool = False
    count: Blank | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    @property
    def kind(self) -> str:
        """The type in lower case."""
        return self.type.lower()

    @property
    def short_name(self) -> str:
        """The last part of the name."""
        return self.name.rpartition("/")[2]

    def get(self, *path: str) -> Any:  # noqa: ANN401
        """Return the value at a path of the body, without case, or ``None``."""
        value: Any = self.body
        for part in path:
            if isinstance(value, Mapping):
                value = get_member(value, part)
            elif isinstance(value, list) and part.isdigit() and int(part) < len(value):
                value = value[int(part)]
            else:
                return value if isinstance(value, Blank) else None
        return None if value is MISSING else value

    def part(self, kind: str, name: Any, body: Mapping[str, Any], position: int) -> Item:  # noqa: ANN401
        """Return a child written inside this resource as a resource of its own."""
        text = self.deployment.engine.evaluator.text(name) if name is not None else str(position)
        shown = _fit(self.deployment.engine.blanks.show(text)) or str(position)
        head, mark, index = self.key.partition("[")
        return Item(
            id=child_id(self.id, kind, text),
            type=f"{self.type}/{kind}",
            name=f"{self.name}/{text}",
            key=f"{head}/{shown}{mark}{index}",
            prefix=self.prefix,
            body=dict(body),
            traces={},
            file=self.file,
            line=self.line,
            deployment=self.deployment,
            parent=self.id,
            conditional=self.conditional,
            existing=self.existing,
        )


@dataclass(slots=True)
class Collected:
    """Every resource of a root, and what could not be counted."""

    items: list[Item] = field(default_factory=list)
    unknowns: list[UnknownRecord] = field(default_factory=list)


def collect(deployment: Deployment, out: Collected) -> None:
    """Add the resources of a deployment and of every deployment inside it."""
    for instance in deployment.all_instances():
        condition = instance.condition
        if condition is False:
            continue
        if instance.declared.module is None:
            out.items.append(_item(instance, isinstance(condition, Blank)))
            continue
        nested = nested_deployment(instance)
        if isinstance(nested, Deployment):
            _module_count(nested, instance, out)
            collect(nested, out)
        elif not nested.key.startswith("module:"):  # those were reported when they were met
            deployment.engine.files.warn(
                "azure_module_not_read",
                f"a module or nested template was not read: {'; '.join(sorted(nested.reasons))}",
                deployment.template.file,
                instance.declared.line,
                f"module {instance.name}",
            )


def _module_count(nested: Deployment, instance: Instance, out: Collected) -> None:
    if instance.index != "*":
        return
    blank = nested_count(instance)
    if blank is not None:
        out.unknowns.append(
            UnknownRecord(
                address=module_prefix(nested).rstrip("."),
                attribute="count",
                reason="; ".join(sorted(blank.reasons)) or "the loop's length is not known",
                fillable=bool(blank.params),
                depends_on_vars=sorted(blank.params),
            )
        )


def nested_count(instance: Instance) -> Blank | None:
    """Return what the number of copies of an instance depends on."""
    return instance.deployment.expansion(instance.declared, instance.parent).unknown


def module_prefix(deployment: Deployment) -> str:
    """Return the address prefix of a deployment (``module.network.module.dns.``)."""
    return "".join(f"module.{name}." for name in deployment.path)


def _item(instance: Instance, undecided: bool) -> Item:
    deployment, declared = instance.deployment, instance.declared
    type_, name, parent = instance.type, instance.name, _parent_id(instance)
    body = instance.body()
    return Item(
        id=instance.id,
        type=type_,
        name=name,
        key=_key(instance),
        prefix=module_prefix(deployment) + ("data." if declared.existing else ""),
        body=body,
        traces={**instance.traces, "_.name": instance.name_trace},
        file=deployment.template.file,
        line=declared.line,
        deployment=deployment,
        parent=parent,
        conditional=undecided or deployment.conditional,
        existing=declared.existing,
        count=nested_count(instance) if instance.index == "*" else None,
    )


def _parent_id(instance: Instance) -> str | None:
    above = instance.above()
    if above is not None:
        return above.id
    if instance.declared.scope is not None:
        try:
            value = instance.deployment.engine.evaluator.eval(instance.declared.scope, instance.env)
        except EvalError:
            return instance.scope_id()
        return value.instance.id if isinstance(value, Runtime) else instance.scope_id()
    if instance.type.count("/") > 1 and "/" in instance.name:
        return instance.id.rpartition("/")[0].rpartition("/")[0]
    if "/providers/" in instance.declared.type:
        return instance.id.rpartition("/providers/")[0]
    return None


def _key(instance: Instance) -> str:
    """Name an instance: by its symbol, or by the resource's name when it has none."""
    symbols: list[str] = []
    level: Instance | None = instance
    while level is not None and level.declared.symbol is not None:
        symbols.append(level.declared.symbol)
        level = level.parent
    if symbols and level is None:
        base = "/".join(reversed(symbols))
        index = _index(instance)
        return base if index is None else f"{base}[{index}]"
    shown = _fit(instance.deployment.engine.blanks.show(instance.name)) or "unnamed"
    return f"{shown}[*]" if instance.index == "*" else shown


def _index(instance: Instance) -> str | None:
    """Return the index of a copy, with those of the loops around it (``2,0``)."""
    found: list[str] = []
    level: Instance | None = instance
    while level is not None:
        if level.index is not None:
            found.append(str(level.index))
        level = level.parent
    if not found:
        return None
    return "*" if "*" in found else ",".join(reversed(found))


def _fit(text: str) -> str:
    """Leave out the characters that addresses use for themselves."""
    return _UNFIT.sub("", text)
