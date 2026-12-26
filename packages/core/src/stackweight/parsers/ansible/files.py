"""Reading files of an Ansible root safely.

No file outside the stack root is read: paths are resolved, links included, and checked
before reading. A file that cannot be read or loaded becomes a warning. Files encrypted whole
with Ansible Vault are listed on the project; values encrypted inline load as
:class:`~stackweight.yamlsafe.VaultValue`.
"""

from __future__ import annotations

import configparser
import os
from pathlib import Path
from typing import Any

from stackweight.models.parsed_stack import StackWarning
from stackweight.models.values import Origin
from stackweight.parsers.ansible.models import AnsibleProject
from stackweight.yamlsafe import MAX_YAML_BYTES, VaultValue, YamlLoadError, load_yaml

VAULT_HEADER = "$ANSIBLE_VAULT"
"""How a file or value encrypted with Ansible Vault starts."""


class FileReader:
    """Reads files inside the stack root, recording what was read and what went wrong."""

    def __init__(self, stack_root: Path, project: AnsibleProject) -> None:
        """Read files under ``stack_root`` (already resolved) for ``project``."""
        self.stack_root = stack_root
        self.project = project
        self.cache: dict[Path, Any] = {}

    def rel(self, path: Path) -> str:
        """Return ``path`` (resolved, inside the stack) relative to the stack root."""
        return path.relative_to(self.stack_root).as_posix()

    def inside(self, path: Path) -> Path | None:
        """Resolve ``path``, links included; ``None`` when it leaves the stack root."""
        resolved = path.resolve()
        if not resolved.is_relative_to(self.stack_root):
            return None
        return resolved

    def warn(
        self, code: str, message: str, file: str | None = None, what: str | None = None
    ) -> None:
        """Record a warning on the project."""
        origin = Origin(file=file) if file else None
        self.project.warnings.append(
            StackWarning(code=code, message=message, origin=origin, what=what)
        )

    def missing(self, message: str, origin: Origin, what: str) -> None:
        """Record tasks that are in no figure."""
        self.project.warnings.append(
            StackWarning(code="ansible_tasks_missing", message=message, origin=origin, what=what)
        )

    def load(self, path: Path) -> Any:  # noqa: ANN401
        """Load ``path`` as YAML, or return ``None`` with a warning."""
        resolved = self.inside(path)
        if resolved is None or not resolved.is_file():
            return None
        if resolved in self.cache:
            return self.cache[resolved]
        rel = self.rel(resolved)
        self.cache[resolved] = None
        if resolved.stat().st_size > MAX_YAML_BYTES:
            self.warn("ansible_file_unreadable", f"{rel}: file larger than the YAML limit", rel)
            return None
        try:
            text = resolved.read_text(encoding="utf-8-sig")
        except UnicodeDecodeError:
            self.warn("ansible_file_unreadable", f"{rel}: not UTF-8 text", rel)
            return None
        self.project.files_parsed.add(rel)
        if text.lstrip().startswith(VAULT_HEADER):
            self.project.vault_files.append(rel)
            self.warn("ansible_vault_file", f"{rel}: encrypted with Ansible Vault; not read", rel)
            return None
        try:
            data = mark_vault(load_yaml(text, track_lines=True))
        except YamlLoadError as exc:
            self.warn("ansible_yaml_error", f"{rel}: {exc}", rel)
            return None
        self.cache[resolved] = data
        return data


def mark_vault(value: Any) -> Any:  # noqa: ANN401
    """Replace inline ``$ANSIBLE_VAULT`` text with :class:`VaultValue`, in place for dicts."""
    if isinstance(value, str) and value.lstrip().startswith(VAULT_HEADER):
        return VaultValue()
    if isinstance(value, dict):
        for key in list(value):
            value[key] = mark_vault(value[key])
    elif isinstance(value, list):
        return [mark_vault(v) for v in value]
    return value


def read_config(path: Path, reader: FileReader) -> dict[str, str]:
    """Read ``inventory`` and ``roles_path`` from the ``[defaults]`` of ``ansible.cfg``."""
    resolved = reader.inside(path)
    if resolved is None or not resolved.is_file() or resolved.stat().st_size > 1_048_576:
        return {}
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        parser.read_string(resolved.read_text(encoding="utf-8-sig"))
    except (configparser.Error, UnicodeDecodeError):
        reader.warn(
            "ansible_config_unreadable", "ansible.cfg could not be read", reader.rel(resolved)
        )
        return {}
    reader.project.files_parsed.add(reader.rel(resolved))
    if not parser.has_section("defaults"):
        return {}
    return {k: v for k, v in parser.items("defaults") if k in ("inventory", "roles_path")}


def walk_files(folder: Path, skip: set[str] | frozenset[str]) -> list[Path]:
    """List regular files under ``folder`` in sorted order, never following links.

    Directories named in ``skip`` and hidden directories are not entered.
    """
    out: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(folder):
        dirnames[:] = sorted(d for d in dirnames if d not in skip and not d.startswith("."))
        directory = Path(dirpath)
        out.extend(directory / f for f in sorted(filenames) if not (directory / f).is_symlink())
    return out
