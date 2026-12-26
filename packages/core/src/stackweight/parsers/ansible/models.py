"""The loaded form of an Ansible project: playbooks, plays, tasks, roles and inventory.

Values read from YAML stay as loaded: plain data, :class:`~stackweight.yamlsafe.VaultValue`
for encrypted values and :class:`~stackweight.yamlsafe.UnsafeText` for ``!unsafe`` text.
Nothing is templated here; templating happens per task in the parser.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Annotated, Any, Literal

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field

from stackweight.models.parsed_stack import StackWarning
from stackweight.models.values import Origin

type Section = Literal["pre_tasks", "roles", "tasks", "post_tasks"]

_CONFIG = ConfigDict(extra="forbid", arbitrary_types_allowed=True)


def with_text_names(variables: Mapping[Any, Any]) -> dict[str, Any]:
    """Return variables whose own names are text; YAML reads ``80:`` as a number.

    The names inside a value stay as they are, since a template asks for ``ports[80]``.
    """
    return {str(name): value for name, value in variables.items()}


Variables = Annotated[dict[str, Any], BeforeValidator(with_text_names)]


class Task(BaseModel):
    """One task, with blocks and static includes already flattened.

    Attributes:
        name: The task's ``name``, if it has one.
        module: The module, fully qualified when it could be resolved.
        args: Module arguments, free-form ``k=v`` text already split.
        loop: The loop items as written (``loop`` or a ``with_*`` keyword), not templated.
        loop_kind: ``loop`` or the lookup after ``with_`` (``items``, ``dict`` ...).
        loop_var: Name the loop item is bound to.
        index_var: Name the loop index is bound to, if ``loop_control`` sets one.
        when: Every condition that applies, outer blocks first.
        vars: The task's own ``vars``.
        block_vars: Variables of the enclosing blocks and imports, inner ones winning.
        include_params: Variables given to the ``include_tasks`` and ``include_role`` around the
            task, which win over facts.
        included: The tasks of the file that ``include_tasks`` reads.
        no_log: Whether the task hides what it does (``no_log``).
        register_as: Variable the task's result is registered as (``register``).
        module_defaults: ``module_defaults`` of the play, blocks and task, merged.
        tags: Tags of the task and of what it is in; one with ``never`` runs only when asked for.
        role: The role the task belongs to, if any.
        section: Where the task sits in its play.
        origin: File and line of the task.
    """

    model_config = _CONFIG

    name: str | None = None
    module: str
    args: Variables = Field(default_factory=dict)
    loop: Any = None
    loop_kind: str | None = None
    loop_var: str = "item"
    index_var: str | None = None
    when: list[Any] = Field(default_factory=list)
    vars: Variables = Field(default_factory=dict)
    block_vars: Variables = Field(default_factory=dict)
    include_params: Variables = Field(default_factory=dict)
    included: list[Task] | None = None
    register_as: str | None = None
    no_log: bool = False
    module_defaults: Variables = Field(default_factory=dict)
    tags: frozenset[str] = frozenset()
    role: str | None = None
    section: Section = "tasks"
    origin: Origin


class RoleRef(BaseModel):
    """A role named by a play or a role dependency.

    ``params`` are written next to the role's name and win over facts; ``vars`` are those of its
    ``vars`` keyword, which lose to a task's own.
    """

    model_config = _CONFIG

    name: str
    params: Variables = Field(default_factory=dict)
    vars: Variables = Field(default_factory=dict)
    when: list[Any] = Field(default_factory=list)
    tags: frozenset[str] = frozenset()


class Role(BaseModel):
    """A role directory: its tasks, defaults, vars and dependencies.

    A role runs once in a play for the same parameters, unless it says ``allow_duplicates``.
    """

    model_config = _CONFIG

    name: str
    path: str
    tasks: list[Task] = Field(default_factory=list)
    defaults: Variables = Field(default_factory=dict)
    vars: Variables = Field(default_factory=dict)
    dependencies: list[RoleRef] = Field(default_factory=list)
    allow_duplicates: bool = False


class NearbyVars(BaseModel):
    """The ``group_vars`` and ``host_vars`` files of one folder, by group and by host."""

    model_config = _CONFIG

    group_vars: dict[str, dict[str, Any]] = Field(default_factory=dict)
    host_vars: dict[str, dict[str, Any]] = Field(default_factory=dict)


class Play(BaseModel):
    """One play.

    ``tasks`` holds pre_tasks, tasks and post_tasks in order; the parser runs the roles after
    the pre_tasks, as Ansible does. ``nearby`` holds the variables next to the playbook that was
    started, when that is not the Ansible root. ``when`` and ``tags`` are those of the play and of
    the ``import_playbook`` that brought it in.
    """

    model_config = _CONFIG

    name: str | None = None
    hosts: str
    vars: Variables = Field(default_factory=dict)
    vars_files: list[str | list[str]] = Field(default_factory=list)
    when: list[Any] = Field(default_factory=list)
    tags: frozenset[str] = frozenset()
    roles: list[RoleRef] = Field(default_factory=list)
    tasks: list[Task] = Field(default_factory=list)
    collections: list[str] = Field(default_factory=list)
    module_defaults: Variables = Field(default_factory=dict)
    nearby: NearbyVars | None = None
    origin: Origin


class Playbook(BaseModel):
    """A playbook file with its plays; imported playbooks are inlined in order."""

    model_config = _CONFIG

    path: str
    plays: list[Play] = Field(default_factory=list)


class InventoryGroup(BaseModel):
    """A group in the inventory."""

    model_config = _CONFIG

    hosts: list[str] = Field(default_factory=list)
    children: list[str] = Field(default_factory=list)
    vars: Variables = Field(default_factory=dict)


class Inventory(BaseModel):
    """Hosts and groups from INI or YAML inventory files.

    ``hosts`` keeps the order hosts were first seen and the variables set on them in the
    inventory itself. ``all`` and ``ungrouped`` always exist.
    """

    model_config = _CONFIG

    hosts: dict[str, dict[str, Any]] = Field(default_factory=dict)
    groups: dict[str, InventoryGroup] = Field(
        default_factory=lambda: {"all": InventoryGroup(), "ungrouped": InventoryGroup()}
    )


class AnsibleProject(BaseModel):
    """Everything the parser needs from one Ansible root.

    Attributes:
        root: The Ansible root, relative to the stack root (``.`` at the top).
        playbooks: Top-level playbooks; playbooks only imported by others are inlined.
        roles: Roles by name.
        inventory: Hosts and groups.
        group_vars: ``group_vars`` files of the root by group.
        host_vars: ``host_vars`` files of the root by host.
        inventory_vars: The same files next to the inventory, which those of the root beat.
        limit: The group of hosts plays are limited to, as ``ansible-playbook --limit`` does.
        vars_files: Files a play's ``vars_files`` may name, by path relative to the stack.
        vault_files: Files encrypted whole with Ansible Vault; their variables are unknown.
        files_parsed: Files read, relative to the stack root.
        warnings: Problems that did not stop loading.
    """

    model_config = _CONFIG

    root: str = "."
    playbooks: list[Playbook] = Field(default_factory=list)
    roles: dict[str, Role] = Field(default_factory=dict)
    inventory: Inventory = Field(default_factory=Inventory)
    group_vars: dict[str, dict[str, Any]] = Field(default_factory=dict)
    host_vars: dict[str, dict[str, Any]] = Field(default_factory=dict)
    inventory_vars: NearbyVars = Field(default_factory=NearbyVars)
    limit: str | None = None
    vars_files: dict[str, dict[str, Any]] = Field(default_factory=dict)
    vault_files: list[str] = Field(default_factory=list)
    files_parsed: set[str] = Field(default_factory=set)
    warnings: list[StackWarning] = Field(default_factory=list)
