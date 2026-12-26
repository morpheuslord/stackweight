"""Turning task lists into flat :class:`Task` lists.

Blocks are flattened with their ``vars``, ``when`` and ``module_defaults`` passed down to
their tasks (``rescue`` sections run only on failure and are left out). Files named by
``import_tasks`` and ``include_tasks`` are read through the ``include`` callback, so the loader
decides which files may be read. An import is put in place; the tasks of an include stay with
it, since its loop and its conditions are looked at when it runs.
"""

from __future__ import annotations

import shlex
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from stackweight.models.parsed_stack import StackWarning
from stackweight.models.values import Origin
from stackweight.parsers.ansible.models import Section, Task
from stackweight.yamlsafe import MarkedDict

TASK_KEYWORDS = frozenset(
    {
        "action", "any_errors_fatal", "args", "async", "become", "become_exe",
        "become_flags", "become_method", "become_user", "changed_when", "check_mode",
        "collections", "connection", "debugger", "delay", "delegate_facts", "delegate_to",
        "diff", "environment", "failed_when", "ignore_errors", "ignore_unreachable",
        "local_action", "loop", "loop_control", "module_defaults", "name", "no_log",
        "notify", "poll", "port", "register", "remote_user", "retries", "run_once", "tags",
        "throttle", "timeout", "until", "vars", "when", "listen",
    }
)  # fmt: skip
"""Task keywords that are never the module name."""

_FREE_FORM = frozenset(
    {"command", "shell", "raw", "script", "win_command", "win_shell", "meta", "include_vars"}
)
_INCLUDE_TASKS = frozenset(
    {
        "import_tasks", "include_tasks", "include",
        "ansible.builtin.import_tasks", "ansible.builtin.include_tasks",
        "ansible.builtin.include",
    }
)  # fmt: skip
_DYNAMIC = frozenset({"include_tasks", "ansible.builtin.include_tasks"})
_BUILTIN = frozenset(
    {
        "add_host", "apt", "assert", "command", "copy", "debug", "dnf", "fail", "file",
        "gather_facts", "get_url", "git", "group", "group_by", "import_role", "include_role",
        "include_vars", "lineinfile", "meta", "package", "pause", "pip", "raw", "script",
        "service", "set_fact", "setup", "shell", "stat", "systemd", "systemd_service",
        "template", "unarchive", "uri", "user", "wait_for", "yum",
    }
)  # fmt: skip
MAX_INCLUDE_DEPTH = 20
"""Deepest chain of task includes followed."""
MAX_INCLUDED_FILES = 5_000
"""Most task files read, one that is included again counted again: files that include each other
twice double with every level."""

type IncludeReader = Callable[[str, str, str], tuple[str, list[Any]] | None]
"""Reads an included task file: (file of the including task, name written, folder that names
also start from) to (the included file relative to the stack, its loaded task list), or ``None``."""


@dataclass(slots=True)
class TaskContext:
    """What a task inherits from the play, role, blocks and includes around it.

    ``base`` is the folder of the playbook or of the role's tasks, where names of included files
    may start as well.
    """

    file: str
    section: Section
    base: str = "."
    role: str | None = None
    collections: tuple[str, ...] = ()
    when: tuple[Any, ...] = ()
    block_vars: Mapping[str, Any] = field(default_factory=dict)
    module_defaults: Mapping[str, Any] = field(default_factory=dict)
    tags: frozenset[str] = frozenset()
    check_mode: object = None
    depth: int = 0


class TaskFlattener:
    """Flattens task lists and resolves module names."""

    def __init__(self, known_modules: frozenset[str], include: IncludeReader) -> None:
        """Create a flattener.

        Args:
            known_modules: Fully qualified module names the parser maps, used to resolve
                short names.
            include: Reads static task includes.
        """
        self.known = known_modules
        self.include = include
        self.warnings: list[StackWarning] = []
        self.includes = 0
        self._by_short: dict[str, list[str]] = {}
        for fqcn in sorted(known_modules):
            self._by_short.setdefault(fqcn.rsplit(".", 1)[-1], []).append(fqcn)

    def flatten(self, items: object, ctx: TaskContext) -> list[Task]:
        """Flatten a task list.

        Args:
            items: The list as loaded from YAML.
            ctx: What the tasks inherit.

        Returns:
            The tasks in order.
        """
        if items is None:
            return []
        if not isinstance(items, list):
            self._warn(ctx.file, None, "task list is not a list")
            return []
        out: list[Task] = []
        for item in items:
            if not isinstance(item, dict):
                self._warn(ctx.file, None, "task is not a mapping")
                continue
            out.extend(self._one(item, ctx))
        return out

    def _one(self, item: dict[str, Any], ctx: TaskContext) -> list[Task]:
        line = item.line if isinstance(item, MarkedDict) else None
        if "block" in item:
            return self._block(item, ctx)
        task = self._task(item, ctx, line)
        if task is None:
            return []
        if task.module in _INCLUDE_TASKS:
            return self._include(task, ctx, line)
        return [task]

    def _block(self, item: dict[str, Any], ctx: TaskContext) -> list[Task]:
        inner = _inherit(ctx, item)
        return self.flatten(item.get("block"), inner) + self.flatten(item.get("always"), inner)

    def _include(self, task: Task, ctx: TaskContext, line: int | None) -> list[Task]:
        name = task.args.get("file", task.args.get("_raw_params"))
        if not isinstance(name, str) or "{{" in name:
            message = f"task include with a templated file name not followed: {name}"
            self._lost(ctx.file, line, message, "an included task file")
            return []
        self.includes += 1
        if self.includes > MAX_INCLUDED_FILES:
            if self.includes == MAX_INCLUDED_FILES + 1:
                message = f"more than {MAX_INCLUDED_FILES} task files; the rest is not counted"
                self._lost(ctx.file, line, message, "more task files")
            return []
        if ctx.depth >= MAX_INCLUDE_DEPTH:
            message = f"task includes nested more than {MAX_INCLUDE_DEPTH}"
            self._lost(ctx.file, line, message, f"task file {name}")
            return []
        found = self.include(ctx.file, name, ctx.base)
        if found is None:
            message = f"included task file not read, so its tasks are not counted: {name}"
            self._lost(ctx.file, line, message, f"task file {name}")
            return []
        file, items = found
        if task.module in _DYNAMIC:
            own = TaskContext(
                file=file,
                section=ctx.section,
                base=ctx.base,
                role=ctx.role,
                collections=ctx.collections,
                tags=ctx.tags,
                check_mode=ctx.check_mode,
                depth=ctx.depth + 1,
            )
            return [task.model_copy(update={"included": self.flatten(items, own)})]
        inner = TaskContext(
            file=file,
            section=ctx.section,
            base=ctx.base,
            role=ctx.role,
            collections=ctx.collections,
            when=tuple(task.when),
            tags=task.tags,
            check_mode=ctx.check_mode,
            block_vars={**ctx.block_vars, **task.vars},
            module_defaults=ctx.module_defaults,
            depth=ctx.depth + 1,
        )
        return self.flatten(items, inner)

    def _task(self, item: dict[str, Any], ctx: TaskContext, line: int | None) -> Task | None:
        candidates = [
            k for k in item if isinstance(k, str) and k not in TASK_KEYWORDS and not _is_loop(k)
        ]
        module: str | None = None
        raw: object = None
        action = item.get("action", item.get("local_action"))
        if len(candidates) == 1:
            module, raw = candidates[0], item[candidates[0]]
        elif not candidates and isinstance(action, str):
            module, _, raw = action.strip().partition(" ")
        elif not candidates and isinstance(action, dict):
            body = dict(action)
            module, raw = str(body.pop("module", "")), body
        if not module:
            self._warn(ctx.file, line, f"task has no single module: {sorted(map(str, item))}")
            return None
        collections = (*_strings(item.get("collections")), *ctx.collections)
        fqcn = self.resolve(module, collections)
        args = _split_args(fqcn, raw)
        if isinstance(item.get("args"), dict):
            args = {**item["args"], **args}
        loop_kind, loop = _loop(item)
        control = item.get("loop_control")
        control = control if isinstance(control, dict) else {}
        defaults = {**ctx.module_defaults, **_mapping(item.get("module_defaults"))}
        # In check mode a module says what it would do, and does not do it.
        only_checks = str(item.get("check_mode", ctx.check_mode)).lower() in ("true", "yes", "on")
        return Task(
            name=str(item["name"]) if item.get("name") is not None else None,
            module=fqcn,
            args=args,
            loop=loop,
            loop_kind=loop_kind,
            loop_var=str(control.get("loop_var") or "item"),
            index_var=str(control["index_var"]) if control.get("index_var") else None,
            when=[*ctx.when, *_conditions(item.get("when")), *([False] if only_checks else [])],
            tags=ctx.tags | read_tags(item.get("tags")),
            vars=_mapping(item.get("vars")),
            block_vars=dict(ctx.block_vars),
            register_as=str(item["register"]) if item.get("register") else None,
            no_log=str(item.get("no_log", "no")).lower() not in ("no", "false", "none"),
            module_defaults=defaults,
            role=ctx.role,
            section=ctx.section,
            origin=Origin(file=ctx.file, line=line),
        )

    def resolve(self, module: str, collections: tuple[str, ...]) -> str:
        """Return the fully qualified name of ``module`` where it can be resolved.

        Short names resolve through the ``collections`` keyword first, then through the
        modules the parser maps when exactly one matches, then to ``ansible.builtin``.
        """
        if module.startswith("ansible.legacy."):
            return "ansible.builtin." + module.removeprefix("ansible.legacy.")
        if "." in module:
            return module
        for collection in collections:
            if f"{collection}.{module}" in self.known:
                return f"{collection}.{module}"
        matches = self._by_short.get(module, [])
        if len(matches) == 1:
            return matches[0]
        if module in _BUILTIN or module in _FREE_FORM:
            return f"ansible.builtin.{module}"
        return module

    def _lost(self, file: str, line: int | None, message: str, what: str) -> None:
        """Warn about tasks that are in no figure."""
        origin = Origin(file=file, line=line)
        self.warnings.append(
            StackWarning(code="ansible_tasks_missing", message=message, origin=origin, what=what)
        )

    def _warn(self, file: str, line: int | None, message: str) -> None:
        self.warnings.append(
            StackWarning(
                code="ansible_task_skipped", message=message, origin=Origin(file=file, line=line)
            )
        )


def _inherit(ctx: TaskContext, block: dict[str, Any]) -> TaskContext:
    return TaskContext(
        file=ctx.file,
        section=ctx.section,
        base=ctx.base,
        role=ctx.role,
        collections=(*_strings(block.get("collections")), *ctx.collections),
        when=(*ctx.when, *_conditions(block.get("when"))),
        tags=ctx.tags | read_tags(block.get("tags")),
        check_mode=block.get("check_mode", ctx.check_mode),
        block_vars={**ctx.block_vars, **_mapping(block.get("vars"))},
        module_defaults={**ctx.module_defaults, **_mapping(block.get("module_defaults"))},
        depth=ctx.depth,
    )


def _is_loop(key: str) -> bool:
    return key.startswith("with_")


def _loop(item: dict[str, Any]) -> tuple[str | None, Any]:
    if "loop" in item:
        return "loop", item["loop"]
    for key in sorted(k for k in item if isinstance(k, str) and _is_loop(k)):
        return key.removeprefix("with_"), item[key]
    return None, None


def _conditions(value: object) -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return list(value)
    return [value]


def read_tags(value: object) -> frozenset[str]:
    """Return the names in a ``tags`` keyword: a list, or text with commas."""
    return frozenset(tag.strip() for text in _strings(value) for tag in text.split(","))


def _strings(value: object) -> tuple[str, ...]:
    if isinstance(value, list):
        return tuple(str(v) for v in value)
    if isinstance(value, str):
        return (value,)
    return ()


def _mapping(value: object) -> dict[str, Any]:
    if isinstance(value, dict):
        return {str(k): v for k, v in value.items()}
    return {}


def _split_args(module: str, raw: object) -> dict[str, Any]:
    """Turn a module's value into an argument mapping, splitting ``k=v`` text."""
    if isinstance(raw, dict):
        return {str(k): v for k, v in raw.items()}
    if raw is None:
        return {}
    if not isinstance(raw, str):
        return {"_raw_params": raw}
    if module.rsplit(".", 1)[-1] in _FREE_FORM or module in _INCLUDE_TASKS:
        return {"_raw_params": raw.strip()}
    return parse_kv(raw)


def parse_kv(text: str) -> dict[str, Any]:
    """Split Ansible's ``key=value`` argument text; anything else goes to ``_raw_params``."""
    try:
        tokens = shlex.split(text)
    except ValueError:
        return {"_raw_params": text}
    args: dict[str, Any] = {}
    rest: list[str] = []
    for token in tokens:
        key, sep, value = token.partition("=")
        if sep and key.isidentifier():
            args[key] = value
        else:
            rest.append(token)
    if rest:
        args["_raw_params"] = " ".join(rest)
    return args
