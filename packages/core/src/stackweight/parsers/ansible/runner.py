"""Run one task statically: loops, ``when`` conditions, arguments and module mapping.

Loops (``loop``, ``with_items``, ``with_list``, ``with_dict``, ``with_together``) expand into
one resource per item when the items are known; an unknown item list gives one ``[*]``
placeholder with an unknown, fillable count. A ``when`` that cannot be evaluated keeps the
resource and marks it ``conditional``; a false one skips it.
"""

from __future__ import annotations

import re
from collections import ChainMap
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from stackweight.models.parsed_stack import UnknownRecord
from stackweight.models.resource import Resource
from stackweight.models.values import Unknown
from stackweight.parsers.ansible.models import Task
from stackweight.parsers.ansible.modules_map import (
    MAX_INSTANCES,
    UNDEFINED,
    MappedTask,
    ModuleMapper,
    PendingReference,
)
from stackweight.parsers.ansible.templating import OMIT, Rendered, Templar, find_unknown

type TaskKind = Literal["resource", "config", "control", "skipped"]

CONTROL_MODULES = frozenset(
    {
        "set_fact", "include_vars", "include_role", "import_role", "include_tasks",
        "import_tasks", "meta", "debug", "assert", "fail", "pause", "add_host", "group_by",
        "set_stats", "setup", "gather_facts", "wait_for", "wait_for_connection",
    }
)  # fmt: skip
"""Modules that steer the run; they are neither resources nor configuration tasks."""

_BARE_VAR = re.compile(r"^\{\{\s*([A-Za-z_][A-Za-z0-9_]*)\s*\}\}$")
_FALSE = ("false", "no", "off", "0", "", "none")


@dataclass(slots=True)
class TaskOutcome:
    """What running one task produced.

    Attributes:
        kind: ``resource`` for a mapped cloud module, ``config`` for any other module that
            ran, ``control`` for modules that steer the run, ``skipped`` when every item was
            skipped by ``when`` or ``state``.
        resources: Resources, in order.
        unknowns: Unknown records.
        names: Cloud names by address.
        references: Arguments naming other resources.
        children: Resources that belong to another one of the task, and which.
        registered: The value bound by ``register``, if any.
        facts: Variables set by ``set_fact``.
        args: Rendered arguments of each item that ran.
        unmapped: How often it ran a cloud's module that has no mapping, so that what the module
            makes is not known.
    """

    kind: TaskKind = "skipped"
    resources: list[Resource] = field(default_factory=list)
    unknowns: list[UnknownRecord] = field(default_factory=list)
    names: dict[str, str] = field(default_factory=dict)
    references: list[PendingReference] = field(default_factory=list)
    children: dict[str, str] = field(default_factory=dict)
    registered: Rendered | None = None
    facts: dict[str, Rendered] = field(default_factory=dict)
    args: list[dict[str, Rendered]] = field(default_factory=list)
    unmapped: int = 0


@dataclass(frozen=True, slots=True)
class Pass:
    """One time an include runs.

    Attributes:
        variables: The loop's variables, for the tasks that are included.
        when: Why it is not known whether it runs, if so.
        loop: Why the items of its loop are not known, if so.
    """

    variables: dict[str, Any]
    when: Unknown | None = None
    loop: Unknown | None = None


class TaskRunner:
    """Evaluates tasks against their variables."""

    def __init__(self, mapper: ModuleMapper, templar: Templar | None = None) -> None:
        """Create a runner over ``mapper``'s module mappings."""
        self.mapper = mapper
        self.templar = templar or mapper.templar

    def run(
        self,
        task: Task,
        variables: Mapping[str, Any],
        *,
        address_prefix: str = "ansible.task",
        name: str = "task",
    ) -> TaskOutcome:
        """Run ``task`` once per loop item.

        Args:
            task: The task.
            variables: Its variables (from :func:`.variables.task_variables`).
            address_prefix: Address up to the canonical type.
            name: Resource name for the task's resources.

        Returns:
            What the task produced.
        """
        outcome = TaskOutcome()
        items, loop_unknown = self._items(task, variables)
        short = task.module.rsplit(".", 1)[-1]
        mapped_any = False
        registered: list[Rendered] = []
        for position, key, item in items:
            # What an item sets, the next one sees: a list can grow in a loop.
            seen = ChainMap(outcome.facts, variables) if outcome.facts else variables  # type: ignore[arg-type]
            scope = self._scope(task, seen, position, item)
            condition = self._condition(task, scope)
            if condition is False:
                registered.append(Unknown.of(f"task skipped by its condition: {name}"))
                continue
            args = self._args(task, scope)
            outcome.args.append(args)
            index: list[int | str] = [] if key is None else [key]
            mapped = self.mapper.map_task(
                task,
                args,
                item,
                address_prefix=address_prefix,
                name=name,
                index=index,
                raw_args=self._raw_args(task),
            )
            if mapped is None:
                outcome.kind = "control" if short in CONTROL_MODULES else "config"
                if short == "set_fact":
                    outcome.facts.update({k: v for k, v in args.items() if k != "cacheable"})
                registered.append(Unknown.of(f"runtime result of task: {name}"))
                continue
            mapped_any = mapped_any or not mapped.skipped
            when = condition if isinstance(condition, Unknown) else None
            bare = _BARE_VAR.match(task.loop) if isinstance(task.loop, str) else None
            self._collect(outcome, mapped, when, loop_unknown, bare.group(1) if bare else None)
            registered.append(_registered(mapped))
        if mapped_any:
            outcome.kind = "resource"
        if outcome.kind == "config" and self.mapper.may_cost(task.module):
            outcome.unmapped = len(registered)
        if task.register_as:
            results: dict[str, Rendered] = {"results": list(registered)}
            outcome.registered = results if task.loop_kind is not None else _merge(registered)
        return outcome

    def passes(self, task: Task, variables: Mapping[str, Any]) -> list[Pass]:
        """Return each time an include runs: once, or once for each item of its loop."""
        items, unknown = self._items(task, variables)
        found: list[Pass] = []
        for position, _, item in items:
            condition = self._condition(task, self._scope(task, variables, position, item))
            if condition is not False:
                when = condition if isinstance(condition, Unknown) else None
                found.append(Pass(_loop_variables(task, position, item), when, unknown))
        return found

    def _items(
        self, task: Task, variables: Mapping[str, Any]
    ) -> tuple[list[tuple[int, int | str | None, Rendered]], Unknown | None]:
        if task.loop_kind is None:
            return [(0, None, None)], None
        items = self._loop_values(task, variables)
        if isinstance(items, Unknown):
            return [(0, "*", items)], items
        keyed = task.loop_kind == "dict"
        out: list[tuple[int, int | str | None, Rendered]] = []
        for i, item in enumerate(items):
            key: int | str = i
            if keyed and isinstance(item, dict) and isinstance(item.get("key"), str):
                key = str(item["key"])
            out.append((i, key, item))
        return out, None

    def _loop_values(self, task: Task, variables: Mapping[str, Any]) -> list[Rendered] | Unknown:
        kind = task.loop_kind
        if kind not in ("loop", "items", "list", "dict", "together", "indexed_items"):
            return Unknown.of(f"lookup not evaluated: {kind}")
        value: Any = self.templar.render(task.loop, variables)
        if isinstance(value, Unknown):
            return value
        if kind == "dict":
            if not isinstance(value, dict):
                return Unknown.of("with_dict needs a mapping")
            value = [{"key": k, "value": v} for k, v in value.items()]
        elif kind == "together":
            if not isinstance(value, list) or not all(isinstance(v, list) for v in value):
                return Unknown.of("with_together needs a list of lists")
            longest = max((len(v) for v in value), default=0)
            value = [[v[i] if i < len(v) else None for v in value] for i in range(longest)]
        elif isinstance(value, str) and kind in ("items", "list"):
            value = [value]
        elif not isinstance(value, list):
            return Unknown.of("loop is not a list")
        if kind == "items":
            value = [x for v in value for x in (v if isinstance(v, list) else [v])]
        elif kind == "indexed_items":
            value = [[i, v] for i, v in enumerate(value)]
        if len(value) > MAX_INSTANCES:
            return Unknown.of(f"loop longer than the limit of {MAX_INSTANCES}")
        return list(value)

    def _scope(
        self, task: Task, variables: Mapping[str, Any], position: int, item: Rendered
    ) -> Mapping[str, Any]:
        loop = _loop_variables(task, position, item)
        return ChainMap(loop, dict(variables)) if loop else variables

    def _condition(self, task: Task, scope: Mapping[str, Any]) -> bool | Unknown:
        """True when every condition holds, False when one fails, else why it is unknown."""
        unknown: Unknown | None = None
        for condition in task.when:
            value: Rendered = condition
            if isinstance(condition, str):
                value = self.templar.evaluate(condition, scope)
            result = _truth(value)
            if result is False:
                return False
            if isinstance(result, Unknown):
                unknown = result if unknown is None else unknown.merge(result)
        return True if unknown is None else unknown

    def _raw_args(self, task: Task) -> dict[str, Any]:
        merged: dict[str, Any] = {}
        groups = self.mapper.defaults_groups(task.module)
        short = task.module.rsplit(".", 1)[-1]
        for key in (*groups, short, task.module):
            defaults = task.module_defaults.get(key)
            if isinstance(defaults, dict):
                merged.update(defaults)
        merged.update(task.args)
        return merged

    def _args(self, task: Task, scope: Mapping[str, Any]) -> dict[str, Rendered]:
        rendered = self.templar.render(self._raw_args(task), scope)
        if not isinstance(rendered, dict):  # pragma: no cover - a dict renders to a dict
            return {}
        return {k: v for k, v in rendered.items() if v != OMIT}

    def _collect(
        self,
        outcome: TaskOutcome,
        mapped: MappedTask,
        when: Unknown | None,
        loop: Unknown | None,
        loop_variable: str | None = None,
    ) -> None:
        resources = mapped.resources
        if when is not None:
            resources = [r.model_copy(update={"conditional": True}) for r in resources]
        outcome.resources.extend(resources)
        outcome.unknowns.extend(mapped.unknowns)
        outcome.names.update(mapped.names)
        outcome.references.extend(mapped.references)
        outcome.children.update(mapped.children)
        for resource in resources:
            if when is not None:
                outcome.unknowns.append(_record(resource.address, "when", when))
            if loop is not None and resource.address.endswith("[*]"):
                record = _record(resource.address, "count", loop)
                outcome.unknowns.append(record.model_copy(update={"variable": loop_variable}))


def _loop_variables(task: Task, position: int, item: Rendered) -> dict[str, Any]:
    if task.loop_kind is None:
        return {}
    loop: dict[str, Any] = {task.loop_var: item, "ansible_loop": {"index0": position}}
    if task.index_var:
        loop[task.index_var] = position
    return loop


def _truth(value: Rendered) -> bool | Unknown:
    unknown = find_unknown(value)
    if unknown is not None:
        return unknown
    if isinstance(value, str):
        text = value.strip().lower()
        return text not in _FALSE
    return bool(value)


def _registered(mapped: MappedTask) -> Rendered:
    """The task's result: unknown until apply, pointing at the resources it describes.

    A module's result describes the resource it manages, not the children made from its
    arguments (a load balancer's ``dns_name`` is not its listener's), so children are left out.
    """
    reasons: set[str] = set()
    for resource in mapped.resources:
        if resource.address in mapped.children:
            continue
        if resource.mode == "data":
            reasons.add(f"data source requires live lookup: {resource.type}")
        else:
            reasons.add(f"known after apply: {resource.address}")
    if not reasons:
        return Unknown.of("resource not created: state is absent")
    return Unknown(frozenset(reasons))


def _merge(values: list[Rendered]) -> Rendered:
    found: Unknown | None = None
    for value in values:
        if isinstance(value, Unknown):
            found = value if found is None else found.merge(value)
    return found if found is not None else Unknown.of("task did not run")  # pragma: no cover


def _record(address: str, attribute: str, unknown: Unknown) -> UnknownRecord:
    undefined = sorted(
        r.removeprefix(UNDEFINED) for r in unknown.reasons if r.startswith(UNDEFINED)
    )
    return UnknownRecord(
        address=address,
        attribute=attribute,
        reason=unknown.reason_text(),
        fillable=all(r.startswith(UNDEFINED) for r in unknown.reasons),
        depends_on_vars=undefined,
    )
