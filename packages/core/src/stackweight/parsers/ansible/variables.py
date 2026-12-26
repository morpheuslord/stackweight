"""Ansible variable precedence for one task.

From lowest to highest: role defaults (those of every role of the play, then of the task's own),
group vars in the inventory (``all`` first, parents before children, then by priority and name),
``group_vars/all`` (next to the inventory, then next to the playbook), the other ``group_vars`` in
the same two steps, host vars (inventory, then ``host_vars``), play ``vars``, ``vars_files``, role
``vars`` (in the same two steps), block vars, task vars, ``include_vars``, facts set by earlier
tasks (``set_fact`` and registered results), role parameters, the variables given to
``include_tasks`` and ``include_role``, and extra vars. Magic variables (``inventory_hostname``,
``group_names``, ``groups``) sit below everything.

Cloud provisioning plays usually run against ``localhost``; variables resolve for the first
inventory host the play's ``hosts`` pattern matches, or for ``localhost``.
"""

from __future__ import annotations

import fnmatch
from collections import ChainMap
from collections.abc import Mapping, Sequence
from typing import Any

from stackweight.parsers.ansible.models import (
    AnsibleProject,
    Inventory,
    NearbyVars,
    Play,
    Task,
)
from stackweight.parsers.ansible.roles import RoleUse

_LOCAL = ("localhost", "127.0.0.1", "::1")
MAX_GROUP_DEPTH = 100
"""Deepest a group is looked for below ``all``; a ring of groups would go on for ever."""


def resolve_host(project: AnsibleProject, pattern: str) -> str:
    """Return the host whose variables a play with ``hosts: pattern`` uses.

    Args:
        project: The loaded project.
        pattern: The play's ``hosts`` value, such as ``all``, ``web:&prod`` or ``db*``.

    Returns:
        The first matching inventory host; ``localhost`` for a local pattern; otherwise the
        first term itself, so a group with no hosts still gets its group variables.
    """
    inventory = project.inventory
    terms = [t.strip() for t in pattern.replace(",", ":").split(":") if t.strip()]
    positive = [t for t in terms if not t.startswith(("!", "&", "~"))] or ["all"]
    if project.limit is not None:
        allowed = _group_hosts(inventory, project.limit, set())
        for term in positive:
            host = next((h for h in _hosts(inventory, term) if h in allowed), None)
            if host is not None:
                return host
    for term in positive:
        host = _first_host(inventory, term)
        if host is not None:
            return host
    first = positive[0]
    return "localhost" if first in _LOCAL else first


def _hosts(inventory: Inventory, term: str) -> list[str]:
    """Return every host a term of a pattern stands for."""
    if term in ("all", "*"):
        return list(inventory.hosts)
    if term in inventory.groups:
        return _group_hosts(inventory, term, set())
    return [h for h in inventory.hosts if fnmatch.fnmatchcase(h, term)]


def _first_host(inventory: Inventory, term: str) -> str | None:
    if term in ("all", "*"):
        return next(iter(inventory.hosts), None)
    if term in inventory.groups:
        members = _group_hosts(inventory, term, set())
        return members[0] if members else None
    if term in inventory.hosts:
        return term
    if any(c in term for c in "*?["):
        for host in inventory.hosts:
            if fnmatch.fnmatchcase(host, term):
                return host
        for group in inventory.groups:
            if fnmatch.fnmatchcase(group, term):
                members = _group_hosts(inventory, group, set())
                if members:
                    return members[0]
    return None


def _group_hosts(inventory: Inventory, group: str, seen: set[str]) -> list[str]:
    if group in seen or group not in inventory.groups:
        return []
    seen.add(group)
    body = inventory.groups[group]
    hosts = list(body.hosts)
    for child in body.children:
        hosts.extend(h for h in _group_hosts(inventory, child, seen) if h not in hosts)
    return hosts


def host_groups(inventory: Inventory, host_or_group: str) -> list[str]:
    """Groups whose variables apply, lowest precedence first (``all`` first).

    For a host: every group that holds it, directly or through child groups. For a group
    with no hosts: the group and its parents.
    """
    parents: dict[str, set[str]] = {}
    for name, group in inventory.groups.items():
        for child in group.children:
            parents.setdefault(child, set()).add(name)
    direct = {n for n, g in inventory.groups.items() if host_or_group in g.hosts}
    if host_or_group in inventory.groups:
        direct.add(host_or_group)
    found: set[str] = set()
    pending = list(direct)
    while pending:
        name = pending.pop()
        if name in found:
            continue
        found.add(name)
        pending.extend(parents.get(name, ()))
    found.add("all")
    depth = _depths(inventory)
    return sorted(found, key=lambda g: (depth.get(g, 1), _priority(inventory, g), g))


def _priority(inventory: Inventory, group: str) -> int:
    held = inventory.groups[group].vars if group in inventory.groups else {}
    text = str(held.get("ansible_group_priority", 1))
    return int(text) if text.lstrip("-").isdigit() else 1


def _depths(inventory: Inventory) -> dict[str, int]:
    """How deep each group is below ``all``, by the longest way there."""
    depth = {"all": 0}
    frontier = ["all"]
    while frontier:
        nxt: list[str] = []
        for group in frontier:
            for child in inventory.groups[group].children if group in inventory.groups else ():
                if depth[group] < MAX_GROUP_DEPTH and depth.get(child, 0) <= depth[group]:
                    depth[child] = depth[group] + 1
                    nxt.append(child)
        frontier = nxt
    return depth


def task_variables(
    project: AnsibleProject,
    play: Play,
    task: Task,
    host_or_group: str,
    extra_vars: Mapping[str, Any],
    *,
    vars_files: Sequence[Mapping[str, Any]] = (),
    facts: Mapping[str, Any] | None = None,
    use: RoleUse | None = None,
    shown: Sequence[RoleUse] = (),
    read: Mapping[str, Any] | None = None,
) -> ChainMap[str, Any]:
    """Build the variables ``task`` sees, highest precedence first.

    Args:
        project: The loaded project.
        play: The play the task runs in.
        task: The task.
        host_or_group: The host from :func:`resolve_host`.
        extra_vars: Extra vars from the scan options; they win over everything.
        vars_files: The play's ``vars_files``, already read, in order.
        facts: Values from ``set_fact`` and registered results of earlier tasks.
        use: The use of the role the task belongs to, if any.
        shown: The uses of roles whose variables every task of the play sees.
        read: Values from ``include_vars`` of earlier tasks.

    Returns:
        A ``ChainMap`` whose first mapping has the highest precedence.
    """
    inventory = project.inventory
    groups = host_groups(inventory, host_or_group)
    layers: list[Mapping[str, Any]] = [_magic(inventory, host_or_group, groups)]
    for role in (*shown, *([use] if use is not None else [])):
        layers += role.default_layers(project)
    layers += [inventory.groups[group].vars for group in groups if group in inventory.groups]
    beside: list[AnsibleProject | NearbyVars] = [project.inventory_vars, project]
    if play.nearby is not None:
        beside.append(play.nearby)
    for some in (["all"], [g for g in groups if g != "all"]):
        layers += [files.group_vars.get(group, {}) for files in beside for group in some]
    layers.append(inventory.hosts.get(host_or_group, {}))
    layers += [files.host_vars.get(host_or_group, {}) for files in beside]
    layers.append(play.vars)
    layers.extend(vars_files)
    for role in shown:
        layers += role.shown_layers(project)
    if use is not None:
        layers += use.variable_layers(project)
    layers += [task.block_vars, task.vars, read or {}, facts or {}]
    layers += [use.params() if use is not None else {}, task.include_params, extra_vars]
    return ChainMap(*(dict(layer) for layer in reversed(layers)))


def _magic(inventory: Inventory, host: str, groups: list[str]) -> dict[str, Any]:
    return {
        "ansible_check_mode": False,
        "inventory_hostname": host,
        "inventory_hostname_short": host.split(".", 1)[0],
        "group_names": sorted(g for g in groups if g not in ("all", "ungrouped")),
        "groups": {name: _group_hosts(inventory, name, set()) for name in inventory.groups},
    }
