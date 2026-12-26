"""Ansible inventories in INI and YAML form.

The INI reader follows Ansible's format strictly: ``[group]`` sections list hosts with
optional ``key=value`` variables, ``[group:children]`` lists child groups and
``[group:vars]`` sets group variables. A value is a Python literal when it reads as one, in both
places: ``count=3`` is a number and ``zones=['a', 'b']`` a list. Lines it cannot read become
warnings. Host ranges such as ``web[01:03]`` expand, up to :data:`MAX_HOST_RANGE` hosts per line.
"""

from __future__ import annotations

import ast
import re
import shlex
from typing import Any

from stackweight.models.parsed_stack import StackWarning
from stackweight.models.values import Origin
from stackweight.parsers.ansible.models import Inventory, InventoryGroup

MAX_HOST_RANGE = 1000
"""Most hosts one ``name[a:b]`` pattern may expand to."""

_SECTION = re.compile(r"^\[([^\]:\s]+)(?::(children|vars))?\]$")
_RANGE = re.compile(r"\[([0-9]+|[a-z]):([0-9]+|[a-z])(?::([0-9]+))?\]")
_IMPLICIT = ("all", "ungrouped")


class InventoryBuilder:
    """Collects hosts and groups from any number of inventory sources."""

    def __init__(self) -> None:
        """Start with the implicit ``all`` and ``ungrouped`` groups."""
        self.inventory = Inventory()
        self.warnings: list[StackWarning] = []

    def group(self, name: str) -> InventoryGroup:
        """Return the group ``name``, creating it under ``all`` when new."""
        groups = self.inventory.groups
        if name not in groups:
            groups[name] = InventoryGroup()
            if name not in _IMPLICIT:
                groups["all"].children.append(name)
        return groups[name]

    def add_host(self, group: str, host: str, variables: dict[str, Any]) -> None:
        """Add ``host`` to ``group`` and merge its variables."""
        self.inventory.hosts.setdefault(host, {}).update(variables)
        members = self.group(group).hosts
        if host not in members:
            members.append(host)

    def add_child(self, parent: str, child: str) -> None:
        """Make ``child`` a child group of ``parent``."""
        self.group(child)
        children = self.group(parent).children
        if child not in children and child != parent:
            children.append(child)

    def finish(self) -> Inventory:
        """Put hosts that belong to no group but ``all`` into ``ungrouped``."""
        grouped = {h for n, g in self.inventory.groups.items() if n != "all" for h in g.hosts}
        ungrouped = self.inventory.groups["ungrouped"].hosts
        for host in self.inventory.hosts:
            if host not in grouped and host not in ungrouped:
                ungrouped.append(host)
        return self.inventory

    def warn(self, file: str, line: int | None, message: str) -> None:
        """Record an inventory line that could not be read."""
        self.warnings.append(
            StackWarning(
                code="ansible_inventory_line",
                message=message,
                origin=Origin(file=file, line=line),
            )
        )

    def read_ini(self, text: str, file: str) -> None:
        """Read an INI inventory.

        Args:
            text: The inventory text.
            file: Its path relative to the stack, for warnings.
        """
        section, kind = "ungrouped", "hosts"
        for number, raw in enumerate(text.splitlines(), start=1):
            line = raw.strip()
            if not line or line.startswith(("#", ";")):
                continue
            if line.startswith("["):
                match = _SECTION.match(line)
                if match is None:
                    self.warn(file, number, f"unreadable section header: {line[:80]}")
                    section, kind = "", "skip"
                    continue
                section, kind = match.group(1), match.group(2) or "hosts"
                self.group(section)
                continue
            if kind == "skip":
                continue
            self._ini_line(line, section, kind, file, number)

    def _ini_line(self, line: str, section: str, kind: str, file: str, number: int) -> None:
        try:
            tokens = shlex.split(line, comments=True)
        except ValueError:
            self.warn(file, number, "unbalanced quotes in inventory line")
            return
        if not tokens:
            return
        if kind == "children":
            self.add_child(section, tokens[0])
            return
        if kind == "vars":
            key, sep, value = line.partition("=")
            if not sep or not key.strip():
                self.warn(file, number, f"expected key=value in [{section}:vars]")
                return
            self.group(section).vars[key.strip()] = _ini_value(value.strip())
            return
        variables: dict[str, Any] = {}
        for token in tokens[1:]:
            key, sep, value = token.partition("=")
            if not sep or not key:
                self.warn(file, number, f"expected key=value after host, got {token[:40]!r}")
                return
            variables[key] = _ini_value(value)
        hosts = expand_host_pattern(tokens[0])
        if hosts is None:
            self.warn(file, number, f"host range too large: {tokens[0][:80]}")
            return
        for host in hosts:
            self.add_host(section, host, variables)

    def read_yaml(self, data: object, file: str) -> None:
        """Read a YAML inventory (``all: {hosts, vars, children}``)."""
        if data is None:
            return
        if not isinstance(data, dict):
            self.warn(file, None, "YAML inventory is not a mapping")
            return
        for name, body in data.items():
            self._yaml_group(str(name), body, file, depth=0)

    def _yaml_group(self, name: str, body: object, file: str, depth: int) -> None:
        group = self.group(name)
        if body is None:
            return
        if not isinstance(body, dict) or depth > 50:
            self.warn(file, None, f"group {name} is not a mapping")
            return
        hosts = body.get("hosts") or {}
        if isinstance(hosts, dict):
            for host, variables in hosts.items():
                expanded = expand_host_pattern(str(host)) or []
                for item in expanded:
                    self.add_host(
                        name, item, dict(variables) if isinstance(variables, dict) else {}
                    )
        variables = body.get("vars")
        if isinstance(variables, dict):
            group.vars.update(variables)
        children = body.get("children") or {}
        if isinstance(children, dict):
            for child, child_body in children.items():
                self.add_child(name, str(child))
                self._yaml_group(str(child), child_body, file, depth + 1)


def expand_host_pattern(pattern: str) -> list[str] | None:
    """Expand ``web[01:03].example.com`` into its hosts.

    Returns:
        The hosts, or ``None`` when the range would produce more than :data:`MAX_HOST_RANGE`.
    """
    match = _RANGE.search(pattern)
    if match is None:
        return [pattern]
    start, end, step_text = match.groups()
    step = int(step_text) if step_text else 1
    if step <= 0:
        return [pattern]
    head, tail = pattern[: match.start()], pattern[match.end() :]
    if start.isdigit() and end.isdigit():
        low, high = int(start), int(end)
        width = len(start) if start.startswith("0") else 0
        items = [str(i).zfill(width) for i in _bounded(low, high, step)]
    elif start.isalpha() and end.isalpha():
        items = [chr(i) for i in _bounded(ord(start), ord(end), step)]
    else:
        return [pattern]
    if len(items) > MAX_HOST_RANGE:
        return None
    out: list[str] = []
    for item in items:
        rest = expand_host_pattern(head + item + tail)
        if rest is None or len(out) + len(rest) > MAX_HOST_RANGE:
            return None
        out.extend(rest)
    return out


def _bounded(low: int, high: int, step: int) -> range:
    if high - low > MAX_HOST_RANGE * step:
        return range(low, low + (MAX_HOST_RANGE + 1) * step, step)
    return range(low, high + 1, step)


def _ini_value(text: str) -> Any:  # noqa: ANN401
    """Read a variable of a host or a group as Ansible does: a Python literal, or else text."""
    if len(text) > 4096:
        return text
    try:
        value = ast.literal_eval(text)
    except (ValueError, SyntaxError, MemoryError, RecursionError):
        return text
    if isinstance(value, bool | int | float | str | list | dict) or value is None:
        return value
    return text
