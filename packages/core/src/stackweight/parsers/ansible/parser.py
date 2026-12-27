"""The Ansible parser: run every playbook statically and assemble a ``ParsedStack``.

Plays run in order: pre_tasks, roles (dependencies first, each role once per play), tasks,
post_tasks. Facts from ``set_fact`` and results bound by ``register`` carry over to later
tasks of the same host. Addresses are ``ansible.<playbook>.<task>.<type>[<index>]``, where
``<playbook>`` and ``<task>`` are slugs of the playbook file name and the task name.

Edges cannot come from a live run, so they come from what is known statically: a value read
from another task's registered result points at that task's resources, and an argument whose
value is the name of another resource (Azure modules name their resource group and network)
points at that resource. See :mod:`.linking`.
"""

from __future__ import annotations

import os
import re
from collections import ChainMap
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import suppress
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from stackweight.models.parsed_stack import (
    SCHEMA_VERSION,
    InventoryStats,
    ParsedStack,
    StackWarning,
    UnknownRecord,
)
from stackweight.models.resource import Resource
from stackweight.models.values import Origin
from stackweight.parsers.ansible.files import walk_files
from stackweight.parsers.ansible.linking import Linker
from stackweight.parsers.ansible.loader import load_project, load_vars_file
from stackweight.parsers.ansible.models import AnsibleProject, Play, RoleRef, Task
from stackweight.parsers.ansible.modules_map import UNDEFINED, ModuleMapper, PendingReference
from stackweight.parsers.ansible.roles import FROM_FILES, RoleUse, role_key
from stackweight.parsers.ansible.runner import TaskRunner
from stackweight.parsers.ansible.secrets import hidden_variables, hide_project, hide_settings
from stackweight.parsers.ansible.templating import Rendered, find_unknown, is_template
from stackweight.parsers.ansible.variables import resolve_host, task_variables
from stackweight.parsers.base import ParseOptions, RootParse
from stackweight.version import __version__

ADDRESS_PREFIX = "ansible."
"""Every Ansible address starts with this."""

MAX_ROLE_DEPTH = 20
"""Deepest chain of roles and task files that include others."""

MAX_INCLUDES = 2_000
"""Most times that roles and task files are included in one parse, loops counted by their items."""

_SLUG = re.compile(r"[^a-z0-9]+")
_ROLE_TASKS = frozenset({"include_role", "import_role"})
_ENDS_PLAY = frozenset({"end_play", "end_host", "end_batch"})


class _Ended(Exception):
    """A ``meta`` task ended its play (``end_play``, ``end_host``) or its role (``end_role``)."""

    def __init__(self, *, role: bool) -> None:
        super().__init__()
        self.role = role


@dataclass(frozen=True, slots=True)
class _Around:
    """What the tasks of a role or an included file take from the task that includes them."""

    use: RoleUse | None = None
    params: Mapping[str, Any] = field(default_factory=dict)
    block_vars: Mapping[str, Any] = field(default_factory=dict)
    when: tuple[Any, ...] = ()
    module_defaults: Mapping[str, Any] = field(default_factory=dict)
    tags: frozenset[str] = frozenset()
    depth: int = 0

    def give(self, task: Task) -> Task:
        """Return ``task`` with what it takes from around it."""
        if not (self.params or self.block_vars or self.when or self.module_defaults or self.tags):
            return task
        return task.model_copy(
            update={
                "include_params": {**self.params, **task.include_params},
                "block_vars": {**self.block_vars, **task.block_vars},
                "when": [*self.when, *task.when],
                "tags": self.tags | task.tags,
                "module_defaults": {**self.module_defaults, **task.module_defaults},
            }
        )


def _utc_now() -> datetime:
    return datetime.now(UTC)


def slug(text: str, fallback: str = "task") -> str:
    """Lower-case ``text`` with runs of other characters turned into ``_``."""
    value = _SLUG.sub("_", text.lower()).strip("_")[:64].strip("_")
    return value or fallback


class AnsibleParser:
    """Parses an Ansible root into a ``ParsedStack``."""

    kind = "ansible"

    def __init__(
        self,
        *,
        mapper: ModuleMapper | None = None,
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        """Create a parser.

        Args:
            mapper: Module mappings; the built-in ones when not given.
            clock: Returns the scan time used for ``created_at``.
        """
        self.mapper = mapper or ModuleMapper.load_builtin()
        self.runner = TaskRunner(self.mapper)
        self.clock = clock

    def parse(self, root: Path, options: ParseOptions) -> ParsedStack:
        """Parse the Ansible root at ``root``; nothing outside it is read."""
        return self.parse_root_with_files(root, root, options).stack

    def parse_root_with_files(
        self, root_dir: Path, stack_root: Path, options: ParseOptions
    ) -> RootParse:
        """Parse the Ansible root in ``root_dir`` of the stack in ``stack_root``.

        Args:
            root_dir: The Ansible root.
            stack_root: The stack root; nothing outside it is read.
            options: ``extra_vars`` apply to every play.

        Returns:
            The parsed stack and the files read, relative to ``stack_root``.
        """
        created_at = self.clock()
        picked = options.picked_for("ansible", root_dir, stack_root)
        project = load_project(
            root_dir,
            stack_root=stack_root,
            known_modules=self.mapper.known_modules,
            inventory=picked.inventory if picked is not None else None,
        )
        project.limit = picked.group if picked is not None else None
        hide_project(project)
        run = _Run(self, project, stack_root.resolve(), options)
        run.all_playbooks()
        stack = run.assemble(created_at, root_dir)
        return RootParse(stack, frozenset(project.files_parsed))


class _Run:
    def __init__(
        self,
        parser: AnsibleParser,
        project: AnsibleProject,
        stack_root: Path,
        options: ParseOptions,
    ) -> None:
        self.parser = parser
        self.runner = parser.runner
        self.templar = parser.runner.templar
        self.project = project
        self.stack_root = stack_root
        self.extra_vars = hidden_variables(options.extra_vars)
        self.resources: dict[str, Resource] = {}
        self.unknowns: list[UnknownRecord] = []
        self.names: dict[str, str] = {}
        self.references: list[PendingReference] = []
        self.region_via: dict[str, str] = {}
        self.children: dict[str, str] = {}
        self.warnings: list[StackWarning] = list(project.warnings)
        self.config_tasks = 0
        self.stems: dict[str, str] = {}
        self.slugs: dict[str, int] = {}
        self.includes = 0

    # running

    def all_playbooks(self) -> None:
        for book in self.project.playbooks:
            facts: dict[str, _HostFacts] = {}
            stem = self._stem(book.path)
            for play in book.plays:
                self._play(stem, play, facts)

    def _stem(self, path: str) -> str:
        base = slug(Path(path).name.removesuffix(Path(path).suffix), "playbook")
        if path in self.stems:  # pragma: no cover - each playbook runs once
            return self.stems[path]
        taken = set(self.stems.values())
        stem, n = base, 1
        while stem in taken:
            n += 1
            stem = f"{base}_{n}"
        self.stems[path] = stem
        return stem

    def _play(self, stem: str, play: Play, facts: dict[str, _HostFacts]) -> None:
        host = resolve_host(self.project, play.hosts)
        host_facts = facts.setdefault(host, _HostFacts())
        ctx = _PlayContext(stem, play, host, host_facts, self._vars_files(play, host))
        sections = {"pre_tasks": [], "tasks": [], "post_tasks": []}  # type: dict[str, list[Task]]
        for task in play.tasks:
            sections.setdefault(task.section, []).append(task)
        uses = [
            RoleUse(role, ref)
            for ref in play.roles
            if (role := self.project.roles.get(ref.name)) is not None
        ]
        inside = [task for use in uses for task in use.role.tasks]
        ctx.shown = [*uses, *self._imported([*inside, *play.tasks], set())]
        plain = _Around(when=tuple(play.when), tags=play.tags)
        with suppress(_Ended):
            self._tasks(ctx, sections["pre_tasks"], plain)
            for use in uses:
                self._role(ctx, use, replace(plain, module_defaults=play.module_defaults))
            self._tasks(ctx, sections["tasks"], plain)
            self._tasks(ctx, sections["post_tasks"], plain)

    def _imported(self, tasks: Iterable[Task], seen: set[str]) -> Iterator[RoleUse]:
        """Yield the roles that tasks import, whose variables the whole play sees."""
        for task in tasks:
            name = task.args.get("name", task.args.get("role"))
            if task.module.rsplit(".", 1)[-1] != "import_role" or not isinstance(name, str):
                continue
            role = self.project.roles.get(role_key(name, task.args))
            if role is None or role.name in seen or task.args.get("public") is False:
                continue
            seen.add(role.name)
            yield RoleUse(role)
            yield from self._imported(role.tasks, seen)

    def _vars_files(self, play: Play, host: str) -> list[Mapping[str, Any]]:
        loaded: list[Mapping[str, Any]] = []
        probe = Task(module="ansible.builtin.debug", origin=play.origin)
        here = Path(play.origin.file).parent
        for entry in play.vars_files:
            variables = task_variables(
                self.project, play, probe, host, self.extra_vars, vars_files=loaded
            )
            data = None
            for written in entry if isinstance(entry, list) else [entry]:  # the first there is
                name = self.templar.render(written, variables)
                for path in (here / name, here / "vars" / name) if isinstance(name, str) else ():
                    if data is None:
                        place = os.path.normpath(path).replace(os.sep, "/")
                        data = load_vars_file(self.project, self.stack_root, place)
            if data is None:
                self._warn(
                    "ansible_vars_file_missing", f"vars file {entry} was not read", play.origin
                )
                continue
            loaded.append(hidden_variables(data))
        self.warnings.extend(w for w in self.project.warnings if w not in self.warnings)
        return loaded

    def _role(
        self, ctx: _PlayContext, use: RoleUse, around: _Around, *, again: bool = False
    ) -> None:
        """Run a role after the roles it depends on; once for the same parameters."""
        if around.depth > MAX_ROLE_DEPTH:
            return
        if not again and not use.role.allow_duplicates:
            if use.ref in ctx.roles_run:
                return
            ctx.roles_run.append(use.ref)
        for needed in use.dependencies(self.project):
            self._role(ctx, needed, replace(around, depth=around.depth + 1))
        when = (*around.when, *use.conditions())
        tags = around.tags.union(*(u.ref.tags for u in (*use.chain, use)))
        try:
            self._tasks(ctx, use.role.tasks, replace(around, use=use, when=when, tags=tags))
        except _Ended as ended:
            if not ended.role:
                raise

    def _tasks(self, ctx: _PlayContext, tasks: Iterable[Task], around: _Around) -> None:
        for task in tasks:
            self._task(ctx, around.give(task), around)

    def _task(self, ctx: _PlayContext, task: Task, around: _Around) -> None:
        if "never" in task.tags and "always" not in task.tags:
            return  # runs only when its tags are asked for
        variables = task_variables(
            self.project,
            ctx.play,
            task,
            ctx.host,
            self.extra_vars,
            vars_files=ctx.vars_files,
            facts=ctx.facts.set,
            use=around.use,
            shown=ctx.shown,
            read=ctx.facts.read,
        )
        short = task.module.rsplit(".", 1)[-1]
        if short in _ROLE_TASKS or task.included is not None:
            self._include(ctx, task, variables, around)
            return
        if short == "meta":
            self._meta(task, variables, around)
        name = self._slug(ctx.stem, task)
        prefix = f"{ADDRESS_PREFIX}{ctx.stem}.{name}"
        outcome = self.runner.run(task, variables, address_prefix=prefix, name=name)
        for resource in outcome.resources:
            self.resources[resource.address] = hide_settings(resource) if task.no_log else resource
            spec = self.parser.mapper.mapping(task.module)
            if spec is not None and spec.placement.region_via:
                self.region_via[resource.address] = spec.placement.region_via
        self.unknowns.extend(outcome.unknowns)
        self.names.update(outcome.names)
        self.references.extend(outcome.references)
        self.children.update(outcome.children)
        if outcome.kind == "config":
            self.config_tasks += 1
        if outcome.unmapped:
            self._warn(
                "ansible_module_not_mapped",
                f"module {task.module} is not mapped to a resource type, so what it makes is not "
                "counted",
                task.origin,
                task.module,
                outcome.unmapped,
            )
        if short == "include_vars":
            for args in outcome.args:
                self._include_vars(ctx, task, args)
        ctx.facts.set.update(hidden_variables(outcome.facts))
        if task.register_as and outcome.registered is not None:
            ctx.facts.set[task.register_as] = outcome.registered

    def _meta(self, task: Task, variables: Mapping[str, Any], around: _Around) -> None:
        """End the play or the role when a task is sure to say so."""
        what = str(task.args.get("_raw_params", ""))
        ends_role = what == "end_role" and around.use is not None
        if not ends_role and what not in _ENDS_PLAY:
            return
        if any(once.when is None for once in self.runner.passes(task, variables)):
            raise _Ended(role=ends_role)

    def _slug(self, stem: str, task: Task) -> str:
        base = slug(task.name or task.module.rsplit(".", 1)[-1])
        key = f"{stem}.{base}"
        self.slugs[key] = self.slugs.get(key, 0) + 1
        count = self.slugs[key]
        return base if count == 1 else f"{base}_{count}"

    def _include(
        self, ctx: _PlayContext, task: Task, variables: Mapping[str, Any], around: _Around
    ) -> None:
        """Run the tasks of an included file or role, once for each item of its loop.

        The conditions of an import belong to each of its tasks; those of an include are looked at
        once, before it.
        """
        if task.module.rsplit(".", 1)[-1] == "import_role":
            block_vars = {**task.block_vars, **task.vars}
            self._include_role(
                ctx, task, variables, self._inside(task, around, block_vars, {}, tuple(task.when))
            )
            return
        for once in self.runner.passes(task, variables):
            self.includes += 1
            if self.includes > MAX_INCLUDES:
                message = f"more than {MAX_INCLUDES} includes; the rest is not counted"
                if self.includes == MAX_INCLUDES + 1:
                    self._warn("ansible_tasks_missing", message, task.origin, "more includes")
                return
            if once.loop is not None:
                message = "loop of an include not known, so its tasks are read once"
                reason = once.loop.reason_text()
                self._warn("ansible_task_skipped", f"{message}: {reason}", task.origin)
            when = (once.when,) if once.when is not None else ()
            params = {**task.vars, **once.variables}
            inside = self._inside(task, around, task.block_vars, params, when)
            if task.included is not None:
                self._tasks(ctx, task.included, inside)
            else:
                scope = ChainMap(once.variables, dict(variables))
                self._include_role(ctx, task, scope, inside)

    @staticmethod
    def _inside(
        task: Task,
        around: _Around,
        block_vars: Mapping[str, Any],
        params: Mapping[str, Any],
        when: tuple[Any, ...],
    ) -> _Around:
        return _Around(
            use=around.use,
            params={**task.include_params, **params},
            block_vars=block_vars,
            when=when,
            module_defaults=task.module_defaults,
            tags=task.tags if task.module.endswith("import_role") else frozenset(),
            depth=around.depth + 1,
        )

    def _include_role(
        self, ctx: _PlayContext, task: Task, variables: Mapping[str, Any], inside: _Around
    ) -> None:
        written = task.args.get("name", task.args.get("role"))
        name = self.templar.render(written, variables)
        files = self.templar.render({k: task.args.get(k) for k in FROM_FILES}, variables)
        known = isinstance(name, str) and isinstance(files, dict) and find_unknown(files) is None
        key = role_key(str(name), files) if known and isinstance(files, dict) else ""
        role = self.project.roles.get(key)
        if role is None or inside.depth > MAX_ROLE_DEPTH:
            # A role that is not in the stack was named when the project was loaded.
            if not known or role is not None or is_template(written):
                message = f"role {written} not run, so its tasks are not counted"
                self._warn("ansible_role_skipped", message, task.origin, f"role {written}")
            return
        chain = (*inside.use.chain, inside.use) if inside.use is not None else ()
        use = RoleUse(role, RoleRef(name=key), chain)
        public = task.args.get("public", task.module.endswith("import_role"))
        if public is True and all(shown.role is not role for shown in ctx.shown):
            ctx.shown = [*ctx.shown, RoleUse(role)]
        self._role(ctx, use, inside, again=task.args.get("allow_duplicates") is not False)

    def _include_vars(self, ctx: _PlayContext, task: Task, args: Mapping[str, Rendered]) -> None:
        name = args.get("file", args.get("_raw_params"))
        if not isinstance(name, str):
            self._warn("ansible_vars_file_missing", "include_vars file not known", task.origin)
            return
        base = Path(task.origin.file).parent
        for candidate in (base / name, base.parent / "vars" / name, base / "vars" / name):
            data = load_vars_file(self.project, self.stack_root, candidate.as_posix())
            if data is not None:
                named = args.get("name")
                ctx.facts.read.update(
                    hidden_variables({named: data} if isinstance(named, str) else data)
                )
                return
        self._warn(
            "ansible_vars_file_missing", f"include_vars file {name} was not read", task.origin
        )

    def _warn(
        self,
        code: str,
        message: str,
        origin: Origin | None,
        what: str | None = None,
        count: int = 1,
    ) -> None:
        self.warnings.append(
            StackWarning(code=code, message=message, origin=origin, what=what, count=count)
        )

    # assembly

    def assemble(self, created_at: datetime, root_dir: Path) -> ParsedStack:
        linker = Linker(self.resources, self.names, self.region_via, self.children)
        edges = linker.link(self.references)
        for missing in linker.missing:
            source = self.resources.get(missing.source)
            self._warn(
                "ansible_reference_not_found",
                f"{missing.source} names {missing.type} {missing.name!r} in {missing.attribute}, "
                "which no task in the stack creates, so it is not linked",
                source.source_ref if source else None,
            )
        resources = sorted(linker.resources.values(), key=lambda r: r.address)
        unknowns = {u.model_dump_json(): u for u in [*self.unknowns, *self._variable_records()]}
        total = len(walk_files(root_dir.resolve(), skip={".git"}))
        parsed = len(self.project.files_parsed)
        warnings = {w.model_dump_json(): w for w in [*self.warnings, *self.project.warnings]}
        return ParsedStack(
            schema_version=SCHEMA_VERSION,
            tool_version=__version__,
            stack_kind="ansible",
            frameworks=["ansible"],
            created_at=created_at,
            resources=resources,
            edges=edges,
            unknowns=sorted(
                unknowns.values(), key=lambda u: (u.address or "", u.attribute or "", u.reason)
            ),
            inventory=InventoryStats(
                files_total=max(total, parsed),
                files_parsed=parsed,
                files_skipped=max(total - parsed, 0),
                config_tasks=self.config_tasks,
            ),
            warnings=sorted(
                warnings.values(),
                key=lambda w: (
                    w.code,
                    w.origin.file if w.origin else "",
                    (w.origin.line or 0) if w.origin else 0,
                    w.message,
                ),
            ),
        )

    def _variable_records(self) -> list[UnknownRecord]:
        names: set[str] = set()
        for record in self.unknowns:
            names.update(record.depends_on_vars)
        for resource in self.resources.values():
            for value in resource.attributes.values():
                if value.is_unknown and value.reason:
                    names.update(
                        r.removeprefix(UNDEFINED)
                        for r in value.reason.split("; ")
                        if r.startswith(UNDEFINED)
                    )
        return [
            UnknownRecord(
                address=None,
                attribute=None,
                reason=f"{UNDEFINED}{name}",
                fillable=True,
                variable=name,
                depends_on_vars=[name],
            )
            for name in sorted(names)
        ]


@dataclass(slots=True)
class _HostFacts:
    """What earlier tasks left for a host: results and ``set_fact`` win over ``include_vars``."""

    set: dict[str, Any] = field(default_factory=dict)
    read: dict[str, Any] = field(default_factory=dict)


class _PlayContext:
    def __init__(
        self,
        stem: str,
        play: Play,
        host: str,
        facts: _HostFacts,
        vars_files: list[Mapping[str, Any]],
    ) -> None:
        self.stem = stem
        self.play = play
        self.host = host
        self.facts = facts
        self.vars_files = vars_files
        self.roles_run: list[RoleRef] = []
        self.shown: list[RoleUse] = []
