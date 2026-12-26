"""Hide the secret variables of an Ansible project before any task reads them.

Ansible has no way to declare a variable secret, so its name decides (``db_password``). Values
encrypted with Ansible Vault are never known. A task with ``no_log`` hides its settings too.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any, Final, cast

from stackweight.hiding.values import hide_named, hide_secret
from stackweight.models.resource import Resource
from stackweight.parsers.ansible.models import AnsibleProject, RoleRef, Task, with_text_names

__all__ = ["hidden_variables", "hide_project", "hide_settings"]

_SETTINGS: Final = re.compile(r"env(ironment)?(_|$)|settings|variables|parameters|metadata")


def hidden_variables(variables: Mapping[str, Any]) -> dict[str, Any]:
    """Return variables with the values of the secret ones hidden."""
    return cast("dict[str, Any]", hide_named(with_text_names(variables)))


def _hide_task(task: Task) -> None:
    task.vars = hidden_variables(task.vars)
    task.block_vars = hidden_variables(task.block_vars)
    for included in task.included or ():
        _hide_task(included)


def _hide_ref(ref: RoleRef) -> None:
    ref.params = hidden_variables(ref.params)
    ref.vars = hidden_variables(ref.vars)


def hide_project(project: AnsibleProject) -> None:
    """Hide the secret variables of a project where they are kept."""
    plays = [p for book in project.playbooks for p in book.plays]
    nearby = {id(p.nearby): p.nearby for p in plays if p.nearby is not None}
    beside = (project.inventory_vars, *nearby.values())
    files = [by_name for n in beside for by_name in (n.group_vars, n.host_vars)]
    for by_name in (project.group_vars, project.host_vars, project.inventory.hosts, *files):
        for name, variables in by_name.items():
            by_name[name] = hidden_variables(variables)
    for group in project.inventory.groups.values():
        group.vars = hidden_variables(group.vars)
    for role in project.roles.values():
        role.defaults = hidden_variables(role.defaults)
        role.vars = hidden_variables(role.vars)
        for ref in role.dependencies:
            _hide_ref(ref)
        for task in role.tasks:
            _hide_task(task)
    for play in plays:
        play.vars = hidden_variables(play.vars)
        for ref in play.roles:
            _hide_ref(ref)
        for task in play.tasks:
            _hide_task(task)


def hide_settings(resource: Resource) -> Resource:
    """Hide the settings of what a task with ``no_log`` declares; the rest decides its price."""
    attributes = {
        name: value.model_copy(update={"value": hide_secret(value.value)})
        if _SETTINGS.search(name) and isinstance(value.value, dict | list)
        else value
        for name, value in resource.attributes.items()
    }
    return resource.model_copy(update={"attributes": attributes})
