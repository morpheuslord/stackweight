"""Load an Ansible root: playbooks, roles, inventory, ``group_vars`` and ``host_vars``.

Every file goes through :class:`~stackweight.parsers.ansible.files.FileReader`, so nothing
outside the stack root is read and a file that cannot be loaded becomes a warning while the
rest of the project still loads.
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

from stackweight.models.values import Origin
from stackweight.parsers.ansible.files import FileReader, read_config, walk_files
from stackweight.parsers.ansible.inventory import InventoryBuilder
from stackweight.parsers.ansible.models import (
    AnsibleProject,
    NearbyVars,
    Play,
    Playbook,
    Role,
    RoleRef,
    Section,
    Task,
    with_text_names,
)
from stackweight.parsers.ansible.roles import FROM_FILES, role_key
from stackweight.parsers.ansible.tasks import TaskContext, TaskFlattener, read_tags
from stackweight.parsers.ansible.templating import is_template
from stackweight.yamlsafe import MAX_YAML_BYTES

_YAML = (".yml", ".yaml")
_VARS_SUFFIXES = ("", ".yml", ".yaml", ".json")
_NOT_PLAYBOOK_DIRS = frozenset(
    {
        "roles", "group_vars", "host_vars", "collections", "vars", "defaults", "tasks",
        "handlers", "templates", "files", "meta", "molecule", "inventory", "inventories",
        ".git", ".github", "library", "filter_plugins", "plugins",
    }
)  # fmt: skip
_INVENTORY_NAMES = (
    "inventory", "inventory.ini", "inventory.yml", "inventory.yaml",
    "hosts", "hosts.ini", "hosts.yml", "hosts.yaml", "inventories",
)  # fmt: skip
_IMPORT_PLAYBOOK = frozenset({"import_playbook", "ansible.builtin.import_playbook"})
_ROLE_MODULES = frozenset({"ansible.builtin.include_role", "ansible.builtin.import_role"})
_ROLE_KEYWORDS = frozenset({"role", "name", "when", "tags", "vars", "become", "become_user"})
_PLAY_KEYWORDS = frozenset(
    {
        "any_errors_fatal", "become", "become_exe", "become_flags", "become_method",
        "become_user", "check_mode", "collections", "connection", "debugger", "diff",
        "environment", "fact_path", "force_handlers", "gather_facts", "gather_subset",
        "gather_timeout", "handlers", "hosts", "ignore_errors", "ignore_unreachable",
        "max_fail_percentage", "module_defaults", "name", "no_log", "order", "port",
        "post_tasks", "pre_tasks", "remote_user", "roles", "run_once", "serial", "strategy",
        "tags", "tasks", "throttle", "timeout", "user", "validate_argspec", "vars",
        "vars_files", "vars_prompt",
    }
)  # fmt: skip
"""https://docs.ansible.com/ansible/latest/reference_appendices/playbooks_keywords.html#play"""
MAX_PLAYBOOK_DEPTH = 20
"""Deepest chain of ``import_playbook`` followed."""
MAX_ROLES_BY_TEMPLATE = 200
"""Most roles loaded for an ``include_role`` whose name is a template."""


def load_project(
    root: Path,
    *,
    stack_root: Path | None = None,
    known_modules: Iterable[str] = (),
    inventory: Path | None = None,
) -> AnsibleProject:
    """Load the Ansible project in ``root``.

    Args:
        root: The Ansible root directory.
        stack_root: The whole stack; nothing outside it is read. Defaults to ``root``.
        known_modules: Fully qualified names of the modules the parser maps, used to
            resolve short module names.
        inventory: The inventory to use, a file or folder, as ``ansible-playbook -i`` takes it;
            the one the configuration names or the usual names when not given.

    Returns:
        The loaded project.
    """
    base = (stack_root or root).resolve()
    here = root.resolve()
    project = AnsibleProject(root=here.relative_to(base).as_posix() or ".")
    loader = _ProjectLoader(here, FileReader(base, project), frozenset(known_modules), inventory)
    loader.run()
    project.warnings.extend(loader.flattener.warnings)
    return project


class _ProjectLoader:
    def __init__(
        self,
        root: Path,
        reader: FileReader,
        known: frozenset[str],
        inventory: Path | None = None,
    ) -> None:
        self.root = root
        self.inventory = inventory
        self.reader = reader
        self.project = reader.project
        self.flattener = TaskFlattener(known, self._include)
        self.reached: set[Path] = set()
        self.config = read_config(root / "ansible.cfg", reader)
        self.role_dirs: list[Path] = [folder / "roles" for folder in self._around()]
        roles_path = self.config.get("roles_path")
        if roles_path:
            self.role_dirs[:0] = [root / p for p in roles_path.split(os.pathsep) if p]

    def run(self) -> None:
        self._inventory()
        self._vars_dirs(self.root, self.project)
        playbooks = self._find_playbooks()
        imported = {t for path, data in playbooks.items() for t in self._imports(path, data)}
        ordered = sorted(playbooks, key=self.reader.rel)
        # Playbooks only imported by others run through them; a ring of playbooks that
        # import each other still runs once, from its first file.
        for path in [p for p in ordered if p not in imported] + ordered:
            if path in self.reached:
                continue
            self.reached.add(path)
            book = Playbook(path=self.reader.rel(path))
            book.plays = self._plays(path, playbooks[path], 0, {path})
            if path.parent != self.root:
                nearby = NearbyVars()
                self._vars_dirs(path.parent, nearby)
                for play in book.plays:
                    play.nearby = nearby
            self.project.playbooks.append(book)

    # inventory and variables

    def _inventory(self) -> None:
        builder = InventoryBuilder()
        sources: list[Path] = []
        configured = self.config.get("inventory")
        if self.inventory is not None:
            sources = [self.inventory]
        elif configured:
            sources = [self.root / p.strip() for p in configured.split(",") if p.strip()]
        else:
            here = [[f / n for n in _INVENTORY_NAMES if (f / n).exists()] for f in self._around()]
            sources = next((found for found in here if found), [])
        for source in sources:
            resolved = self.reader.inside(source)
            if resolved is None:
                self.reader.warn("ansible_outside_stack", f"inventory {source.name} is outside")
                continue
            if resolved.is_dir():
                for path in walk_files(resolved, skip={"group_vars", "host_vars"}):
                    self._inventory_file(path, builder)
                self._vars_dirs(resolved, self.project.inventory_vars)
            elif resolved.is_file():
                self._inventory_file(resolved, builder)
                self._vars_dirs(resolved.parent, self.project.inventory_vars)
        self.project.inventory = builder.finish()
        self.project.warnings.extend(builder.warnings)

    def _around(self) -> list[Path]:
        """Return the root and the folders above it in the stack, nearest first.

        Playbooks may have a folder of their own, next to the inventory and the roles, which a run
        is then given by ``-i`` and ``ANSIBLE_ROLES_PATH``.
        """
        top = self.reader.stack_root
        return [f for f in (self.root, *self.root.parents) if f.is_relative_to(top)]

    def _inventory_file(self, path: Path, builder: InventoryBuilder) -> None:
        if path.suffix in _YAML:
            builder.read_yaml(self.reader.load(path), self.reader.rel(path))
            return
        if path.suffix not in ("", ".ini", ".cfg"):
            return
        rel = self.reader.rel(path)
        if path.stat().st_size > MAX_YAML_BYTES:
            self.reader.warn("ansible_file_unreadable", f"{rel}: the inventory is too large", rel)
            return
        try:
            text = path.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            message = (
                f"{rel}: the inventory is not UTF-8 text, so its groups and values are missing"
            )
            self.reader.warn("ansible_file_unreadable", message, rel)
            return
        self.project.files_parsed.add(self.reader.rel(path))
        builder.read_ini(text, self.reader.rel(path))

    def _vars_dirs(self, directory: Path, into: AnsibleProject | NearbyVars) -> None:
        """Read the variables next to a playbook or an inventory.

        Of a folder and files with one name (``all`` and ``all.yml``), Ansible reads the first.
        """
        for kind, target in (("group_vars", into.group_vars), ("host_vars", into.host_vars)):
            folder = directory / kind
            if not folder.is_dir() or self.reader.inside(folder) is None:
                continue
            read: set[str] = set()
            for entry in sorted(folder.iterdir(), key=_vars_order):
                name = entry.name.removesuffix(entry.suffix) if entry.is_file() else entry.name
                if (entry.is_file() and entry.suffix not in _VARS_SUFFIXES) or name in read:
                    continue
                read.add(name)
                files = walk_files(entry, skip=set()) if entry.is_dir() else [entry]
                merged = target.setdefault(name, {})
                for path in files:
                    data = self.reader.load(path)
                    if isinstance(data, dict):
                        merged.update(data)

    # playbooks

    def _find_playbooks(self) -> dict[Path, list[Any]]:
        found: dict[Path, list[Any]] = {}
        for path in walk_files(self.root, skip=_NOT_PLAYBOOK_DIRS):
            if path.suffix not in _YAML:
                continue
            data = self.reader.load(path)
            if _is_playbook(data):
                found[path] = data
        return found

    def _imports(self, path: Path, data: list[Any]) -> list[Path]:
        """Playbooks that ``data`` imports; they run only through the importing playbook."""
        targets: list[Path] = []
        for item in data:
            target = next((item[k] for k in _IMPORT_PLAYBOOK if k in item), None)
            if isinstance(target, str) and "{{" not in target:
                resolved = self.reader.inside(path.parent / target)
                if resolved is not None and resolved != path:
                    targets.append(resolved)
        return targets

    def _plays(self, path: Path, data: list[Any], depth: int, seen: set[Path]) -> list[Play]:
        rel = self.reader.rel(path)
        plays: list[Play] = []
        for item in data:
            target = next((item[k] for k in _IMPORT_PLAYBOOK if k in item), None)
            if target is not None:
                plays.extend(self._import(path, str(target), depth, seen, item))
                continue
            plays.append(self._play(path, rel, item))
        return plays

    def _import(
        self, path: Path, target: str, depth: int, seen: set[Path], item: dict[str, Any]
    ) -> list[Play]:
        rel = self.reader.rel(path)
        if "{{" in target:
            self.reader.warn(
                "ansible_import_skipped", f"templated import {target!r} not followed", rel
            )
            return []
        resolved = self.reader.inside(path.parent / target)
        if resolved is None:
            self.reader.warn("ansible_outside_stack", f"import {target} is outside the stack", rel)
            return []
        if resolved in seen or depth >= MAX_PLAYBOOK_DEPTH:
            self.reader.warn(
                "ansible_import_skipped", f"import {target} repeats or is too deep", rel
            )
            return []
        self.reached.add(resolved)
        data = self.reader.load(resolved)
        if not _is_playbook(data):
            self.reader.warn("ansible_import_skipped", f"import {target} is not a playbook", rel)
            return []
        plays = self._plays(resolved, data, depth + 1, seen | {resolved})
        given = item["vars"] if isinstance(item.get("vars"), dict) else {}
        for play in plays:
            play.vars = {**play.vars, **with_text_names(given)}
            play.when = [*_as_list(item.get("when")), *play.when]
            play.tags |= read_tags(item.get("tags"))
        return plays

    def _play(self, path: Path, rel: str, item: dict[str, Any]) -> Play:
        line = getattr(item, "line", None)
        for key in sorted(str(k) for k in item if k not in _PLAY_KEYWORDS):
            message = f"a play has {key}, which Ansible does not know, so what it holds is not read"
            self.reader.warn("ansible_play_key", message, rel, f"{key} of a play")
        hosts = item.get("hosts", "localhost")
        if isinstance(hosts, list):
            hosts = ",".join(str(h) for h in hosts)
        collections = tuple(str(c) for c in _listed(item.get("collections")) if isinstance(c, str))
        raw_defaults = item.get("module_defaults")
        defaults: dict[str, Any] = dict(raw_defaults) if isinstance(raw_defaults, dict) else {}
        tasks: list[Task] = []
        sections: tuple[Section, ...] = ("pre_tasks", "tasks", "post_tasks")
        for section in sections:
            ctx = TaskContext(
                file=rel,
                section=section,
                base=os.path.dirname(rel),
                collections=collections,
                module_defaults=defaults,
                check_mode=item.get("check_mode"),
            )
            tasks.extend(self.flattener.flatten(item.get(section), ctx))
            if section == "tasks":
                self._handlers(item.get("handlers"), ctx)
        roles = [r for r in (_role_ref(e) for e in _listed(item.get("roles"))) if r is not None]
        for ref in roles:
            self._role(ref.name, path.parent)
        self._task_roles(tasks, path.parent)
        prompts = {
            str(asked["name"]): asked["default"]
            for asked in _listed(item.get("vars_prompt"))
            if isinstance(asked, dict) and "name" in asked and asked.get("default") is not None
        }
        given = item["vars"] if isinstance(item.get("vars"), dict) else {}
        return Play(
            name=str(item["name"]) if item.get("name") else None,
            hosts=str(hosts),
            vars={**given, **prompts},
            vars_files=[
                [str(f) for f in names] if isinstance(names, list) else str(names)
                for names in _as_list(item.get("vars_files"))
            ],
            tags=read_tags(item.get("tags")),
            roles=roles,
            tasks=tasks,
            collections=list(collections),
            module_defaults=dict(defaults),
            origin=Origin(file=rel, line=line),
        )

    # roles and includes

    def _handlers(self, items: object, ctx: TaskContext) -> None:
        """Tell of cloud modules in handlers, which run only after a change and are not read."""
        for task in self.flattener.flatten(items, ctx):
            if task.module in self.flattener.known:
                message = f"handlers are not run, so what {task.module} makes is not counted"
                self.reader.missing(message, task.origin, task.module)

    def _task_roles(self, tasks: Iterable[Task], base: Path) -> None:
        """Load the roles that tasks include or import."""
        for task in tasks:
            self._task_roles(task.included or (), base)
            name = task.args.get("name", task.args.get("role"))
            if task.module in _ROLE_MODULES and isinstance(name, str):
                for each in self._all_roles() if is_template(name) else (name,):
                    self._role(each, base, task.args)

    def _all_roles(self) -> list[str]:
        """Return the roles of the stack, any of which a templated name may stand for."""
        folders = [f for f in map(self.reader.inside, self.role_dirs) if f is not None]
        names = {d.name for f in folders if f.is_dir() for d in f.iterdir() if d.is_dir()}
        return sorted(names)[:MAX_ROLES_BY_TEMPLATE]

    def _role(self, name: str, base: Path, args: Mapping[str, Any] | None = None) -> Role | None:
        files = {arg: str((args or {}).get(arg) or "main") for arg in FROM_FILES}
        key = role_key(name, args or {})
        if key in self.project.roles:
            return self.project.roles[key]
        directory = self._find_role(name, base)
        if directory is None:
            message = f"role {name} is not in the stack, so its tasks are not counted"
            self.reader.warn("ansible_role_missing", message, what=f"role {name}")
            return None
        role = Role(name=key, path=self.reader.rel(directory))
        self.project.roles[key] = role
        role.defaults = self._role_vars(directory / "defaults", files["defaults_from"])
        role.vars = self._role_vars(directory / "vars", files["vars_from"])
        meta = self.reader.load(directory / "meta" / "main.yml") or self.reader.load(
            directory / "meta" / "main.yaml"
        )
        if isinstance(meta, dict):
            deps = [_role_ref(d) for d in _listed(meta.get("dependencies"))]
            role.dependencies = [d for d in deps if d is not None]
            role.allow_duplicates = meta.get("allow_duplicates") is True
        for ending in (".yml", ".yaml", ""):
            file = directory / "tasks" / f"{files['tasks_from']}{ending}"
            data = self.reader.load(file)
            if data is not None:
                rel = self.reader.rel(file.resolve())
                home = f"{role.path}/tasks"
                ctx = TaskContext(file=rel, section="roles", base=home, role=key)
                role.tasks = self.flattener.flatten(data, ctx)
                break
        for main in ("main.yml", "main.yaml"):
            rel = f"{role.path}/handlers/{main}"
            ctx = TaskContext(file=rel, section="roles", base=f"{role.path}/tasks", role=key)
            self._handlers(self.reader.load(directory / "handlers" / main), ctx)
        for dep in role.dependencies:
            self._role(dep.name, base)
        self._task_roles(role.tasks, base)
        return role

    def _find_role(self, name: str, base: Path) -> Path | None:
        candidates = [base / name] if "/" in name else []
        short = name.rsplit(".", 1)[-1] if name.count(".") >= 2 else name
        for folder in [base / "roles", *self.role_dirs]:
            candidates += [folder / name, folder / short]
        for candidate in candidates:
            resolved = self.reader.inside(candidate)
            if resolved is not None and resolved.is_dir():
                return resolved
        return None

    def _role_vars(self, folder: Path, main: str) -> dict[str, Any]:
        merged: dict[str, Any] = {}
        for ending in (".yml", ".yaml", ""):
            path = folder / f"{main}{ending}"
            files = walk_files(path, skip=set()) if path.is_dir() else [path]
            for file in files:
                data = self.reader.load(file)
                if isinstance(data, dict):
                    merged.update(data)
        return merged

    def _include(self, including: str, name: str, base: str) -> tuple[str, list[Any]] | None:
        resolved = self.reader.inside(self.reader.stack_root / including)
        if resolved is None:
            return None  # pragma: no cover - including files are always inside
        beside = resolved.parent
        for folder in (beside, beside.parent / "tasks", self.reader.stack_root / base):
            target = self.reader.inside(folder / name)
            if target is not None and target.is_file():
                data = self.reader.load(target)
                return self.reader.rel(target), data if isinstance(data, list) else []
        return None


def load_vars_file(project: AnsibleProject, stack_root: Path, rel: str) -> dict[str, Any] | None:
    """Read a play's ``vars_files`` entry once its name is known.

    Args:
        project: The project; read files and warnings are recorded on it.
        stack_root: The stack root.
        rel: The file, relative to the stack root.

    Returns:
        The file's variables, or ``None`` when it is missing, outside the stack or not a
        mapping.
    """
    if rel in project.vars_files:
        return project.vars_files[rel]
    reader = FileReader(stack_root.resolve(), project)
    data = reader.load(reader.stack_root / rel)
    if not isinstance(data, dict):
        return None
    project.vars_files[rel] = data
    return data


def _vars_order(entry: Path) -> tuple[int, str]:
    """Sort folders of variables before files, and files by their ending as Ansible tries them."""
    known = entry.is_file() and entry.suffix in _VARS_SUFFIXES
    return (_VARS_SUFFIXES.index(entry.suffix) if known else 0, entry.name)


def _is_playbook(data: object) -> bool:
    return (
        isinstance(data, list)
        and bool(data)
        and all(
            isinstance(p, dict) and ("hosts" in p or any(k in p for k in _IMPORT_PLAYBOOK))
            for p in data
        )
    )


def _role_ref(entry: object) -> RoleRef | None:
    if isinstance(entry, str):
        return RoleRef(name=entry)
    if not isinstance(entry, dict):
        return None
    name = entry.get("role", entry.get("name"))
    if not isinstance(name, str):
        return None
    params = {str(k): v for k, v in entry.items() if k not in _ROLE_KEYWORDS}
    own = entry.get("vars")
    return RoleRef(
        name=name,
        params=params,
        vars=own if isinstance(own, dict) else {},
        when=_as_list(entry.get("when")),
        tags=read_tags(entry.get("tags")),
    )


def _listed(value: object) -> list[Any]:
    return value if isinstance(value, list) else []


def _as_list(value: object) -> list[Any]:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]
