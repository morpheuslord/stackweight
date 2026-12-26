"""Roles in use: which variables a role's tasks see, and which it shows to its play.

A role is used by a play, by a role that depends on it, or by an ``include_role`` or
``import_role`` task. Its tasks see its own defaults and variables, those of its dependencies and
those of the roles that brought it in. The roles of a play, and those it imports, show their
defaults and variables to every task of that play, as Ansible does.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any, Final

from stackweight.parsers.ansible.models import AnsibleProject, Role, RoleRef

__all__ = ["FROM_FILES", "RoleUse", "role_key"]

FROM_FILES: Final = ("tasks_from", "vars_from", "defaults_from")
"""Arguments of ``include_role`` that name another file than ``main``."""

type Layer = Mapping[str, Any]


def role_key(name: str, args: Mapping[str, Any]) -> str:
    """Name a role as its ``include_role`` arguments load it: the same role with other files."""
    other = [f"{arg}={args[arg]}" for arg in FROM_FILES if args.get(arg)]
    return " ".join((name, *other))


@dataclass(frozen=True, slots=True)
class RoleUse:
    """One use of a role.

    Attributes:
        role: The role.
        ref: How it was asked for: its parameters, variables and conditions.
        chain: The uses that brought it in, outermost first.
    """

    role: Role
    ref: RoleRef = field(default_factory=lambda: RoleRef(name=""))
    chain: tuple[RoleUse, ...] = ()

    def dependencies(self, project: AnsibleProject) -> list[RoleUse]:
        """Return the uses of the roles this one depends on, in order."""
        chain = (*self.chain, self)
        found = [(project.roles.get(ref.name), ref) for ref in self.role.dependencies]
        return [RoleUse(role, ref, chain) for role, ref in found if role is not None]

    def conditions(self) -> list[Any]:
        """Return the conditions of the use and of those that brought it in."""
        return [c for use in (*self.chain, self) for c in use.ref.when]

    def default_layers(self, project: AnsibleProject) -> list[Layer]:
        """Return the defaults its tasks see, lowest first."""
        below = [role.defaults for role in _all_dependencies(project, self.role)]
        return [*below, *(use.role.defaults for use in self.chain), self.role.defaults]

    def variable_layers(self, project: AnsibleProject) -> list[Layer]:
        """Return the variables of roles its tasks see, lowest first."""
        layers: list[Layer] = []
        for use in self.chain:
            layers += [use.ref.vars, use.role.vars]
        layers += [role.vars for role in _all_dependencies(project, self.role)]
        return [*layers, self.role.vars, self.ref.vars]

    def shown_layers(self, project: AnsibleProject) -> list[Layer]:
        """Return the variables every task of the play sees, lowest first."""
        return [*(r.vars for r in _all_dependencies(project, self.role)), self.role.vars]

    def params(self) -> dict[str, Any]:
        """Return the parameters given to the role and to those that brought it in."""
        merged: dict[str, Any] = {}
        for use in (*self.chain, self):
            merged.update(use.ref.params)
        return merged


def _all_dependencies(project: AnsibleProject, role: Role) -> list[Role]:
    return list(_walk(project, role, {role.name}))


def _walk(project: AnsibleProject, role: Role, seen: set[str]) -> Iterator[Role]:
    for ref in role.dependencies:
        found = project.roles.get(ref.name)
        if found is None or found.name in seen:
            continue
        seen.add(found.name)
        yield from _walk(project, found, seen)
        yield found
