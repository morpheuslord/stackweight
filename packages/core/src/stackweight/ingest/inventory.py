"""Stack kind detection: find the roots of every framework in a directory tree.

Detection reads files but never runs anything. Terraform module calls are found with a light
scan for local ``source`` paths; full parsing happens in the Terraform parser. Symbolic links
are never followed, so an extracted upload or a scanned directory cannot point detection at
files outside its root.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from stackweight.ingest.finders import FINDERS
from stackweight.ingest.tree import Tree, loose_text
from stackweight.models.parsed_stack import Framework
from stackweight.yamlsafe import MAX_YAML_BYTES, YamlLoadError, load_yaml

SKIPPED_DIRS = frozenset({".git", ".hg", ".svn", ".stackweight"})
"""Directories that never hold code to read."""
_TERRAFORM_SUFFIXES = (".tf", ".tf.json")
_YAML_SUFFIXES = (".yml", ".yaml")
_DOWNLOADED_MODULES = ".terraform"
_IMPORT_KEYS = frozenset({"import_playbook", "ansible.builtin.import_playbook"})
_VAULT_HEADER = "$ANSIBLE_VAULT"
# `source = "./x"` in HCL or `"source": "./x"` in JSON, for local paths only.
_PLAY = re.compile(
    r"^(?:-\s+|\s+)(?:hosts|(?:ansible\.builtin\.)?import_playbook)\s*:", re.MULTILINE
)
_LOCAL_SOURCE = re.compile(r'(?:\bsource\s*=|"source"\s*:)\s*"(\.{1,2}(?:[/\\][^"\n]*)?)"')

type StackKind = Framework | Literal["mixed", "empty"]


class StackInventory(BaseModel):
    """What a directory tree holds.

    Attributes:
        kind: The framework, ``mixed`` for more than one or ``empty`` for none.
        roots: Where each framework found has its roots, relative to the scanned root and
            sorted. A root is a directory, or a file for frameworks whose unit is a template
            (CloudFormation, ARM, Bicep).
        terraform_roots: Directories with Terraform files that no other Terraform directory
            calls as a local module, relative to the scanned root and sorted. Directories
            under ``.terraform`` (downloaded modules) are never roots.
        ansible_roots: Directories holding a playbook or an ``ansible.cfg``, relative to the
            scanned root and sorted. A root inside another Ansible root is folded into it.
        files_total: Regular files seen, linked files and version control metadata excluded.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    kind: StackKind
    roots: dict[Framework, list[Path]]
    files_total: int

    def only(self, roots: Mapping[Framework, Sequence[Path]]) -> StackInventory:
        """Return the same tree with fewer roots."""
        kept: dict[Framework, list[Path]] = {f: list(r) for f, r in roots.items() if r}
        return self.model_copy(update={"roots": kept, "kind": _kind(list(kept))})

    @property
    def terraform_roots(self) -> list[Path]:
        """The Terraform root modules."""
        return self.roots.get("terraform", [])

    @property
    def ansible_roots(self) -> list[Path]:
        """The Ansible roots."""
        return self.roots.get("ansible", [])


def detect_stack(root: Path) -> StackInventory:
    """Detect the kind of stack under ``root`` and where its roots are.

    Args:
        root: The directory to scan, such as an extraction root or a local checkout.

    Returns:
        The stack kind, the roots of each framework, and the file count.

    Raises:
        NotADirectoryError: ``root`` is not a directory.
    """
    base = root.resolve()
    if not base.is_dir():
        msg = f"not a directory: {root}"
        raise NotADirectoryError(msg)
    terraform: dict[Path, list[Path]] = {}
    ansible: set[Path] = set()
    files_total = 0
    tree = Tree(base)
    for directory, files, links in _walk(base):
        files_total += len(files)
        tree.add(files)
        rel = directory.relative_to(base)
        # Terraform follows a link to a file, and so does the parser: many modules share one.
        files += [p for p in links if p.name.endswith(_TERRAFORM_SUFFIXES) and p.is_file()]
        downloaded = _DOWNLOADED_MODULES in rel.parts
        for path in files:
            name = path.name
            if name.endswith(_TERRAFORM_SUFFIXES) and not downloaded:
                terraform.setdefault(rel, []).append(path)
            elif name == "ansible.cfg" or (name.endswith(_YAML_SUFFIXES) and _is_playbook(path)):
                ansible.add(rel)
    roots: dict[Framework, list[Path]] = {
        "terraform": _terraform_roots(base, terraform),
        "ansible": _outermost(ansible),
    }
    for framework, finder in FINDERS:
        roots[framework] = sorted(finder(tree), key=Path.as_posix)
    roots = {name: found for name, found in roots.items() if found}
    return StackInventory(kind=_kind(list(roots)), roots=roots, files_total=files_total)


def tree_for(framework: Framework, base: Path) -> Tree:
    """Return the files of ``base`` as the finder of ``framework`` sees them.

    The finders before it have claimed theirs, so a parser that looks for its files again finds
    the same ones the stack detector did.
    """
    tree = Tree(base)
    for _, files in walk_files(base):
        tree.add(files)
    for name, finder in FINDERS:
        if name == framework:
            break
        finder(tree)
    return tree


def walk_files(base: Path) -> Iterable[tuple[Path, list[Path]]]:
    """Yield each directory with its regular files, never following links."""
    for directory, files, _ in _walk(base):
        yield directory, files


def _walk(base: Path) -> Iterable[tuple[Path, list[Path], list[Path]]]:
    """Yield each directory with its regular files and the links that stand for a file."""
    for dirpath, dirnames, filenames in os.walk(base):  # followlinks is False by default
        directory = Path(dirpath)
        dirnames[:] = sorted(d for d in dirnames if d not in SKIPPED_DIRS)
        files = [directory / name for name in sorted(filenames)]
        links = [f for f in files if f.is_symlink()]
        yield directory, [f for f in files if f not in links and f.is_file()], links


def _terraform_roots(base: Path, dirs: dict[Path, list[Path]]) -> list[Path]:
    calls: dict[Path, set[Path]] = {
        d: _local_module_calls(base, d, files) & dirs.keys() for d, files in dirs.items()
    }
    called = {target for targets in calls.values() for target in targets}
    roots = {d for d in dirs if d not in called}
    reached = set(roots)
    pending = list(roots)
    while pending:
        for target in calls[pending.pop()]:
            if target not in reached:
                reached.add(target)
                pending.append(target)
    # Directories reached from no root only call each other in a cycle; keep them visible.
    return sorted(roots | (dirs.keys() - reached), key=Path.as_posix)


def _local_module_calls(base: Path, directory: Path, files: list[Path]) -> set[Path]:
    targets: set[Path] = set()
    for path in files:
        text = path.read_text(encoding="utf-8-sig", errors="replace")
        for match in _LOCAL_SOURCE.finditer(text):
            source = match.group(1).replace("\\", "/")
            target = Path(os.path.normpath(base / directory / source))
            if target.is_relative_to(base) and (rel := target.relative_to(base)) != directory:
                targets.add(rel)
    return targets


def _is_playbook(path: Path) -> bool:
    """Whether ``path`` is a list of plays (each has ``hosts``) or playbook imports."""
    if path.stat().st_size > MAX_YAML_BYTES:
        return False
    text = loose_text(path.read_bytes())  # the parser says that it is not UTF-8
    if text.lstrip().startswith(_VAULT_HEADER) or not _may_be_playbook(text):
        return False
    try:
        data: Any = load_yaml(text)
    except YamlLoadError:
        # A broken playbook still counts, so that the parser can say what is wrong with it.
        return _PLAY.search(text) is not None
    return (
        isinstance(data, list)
        and bool(data)
        and all(isinstance(play, dict) and _is_play(play) for play in data)
    )


def _may_be_playbook(text: str) -> bool:
    """Whether loading the YAML is worth it: a playbook is a list that names hosts or imports.

    Large templates of other frameworks are mappings, and reading one as YAML takes seconds.
    """
    if "hosts" not in text and "import_playbook" not in text:
        return False
    for raw in text.splitlines():
        line = raw.strip().lstrip("\ufeff")
        if line.startswith("---"):
            line = line.strip("- \t") and line.removeprefix("---").strip()
        if line and not line.startswith(("#", "%")):
            return line.startswith(("-", "[", "&", "!"))
    return False


def _is_play(play: dict[Any, Any]) -> bool:
    return "hosts" in play or any(key in play for key in _IMPORT_KEYS)


def _outermost(dirs: set[Path]) -> list[Path]:
    kept: list[Path] = []
    for d in sorted(dirs, key=lambda p: (len(p.parts), p.as_posix())):
        if not any(d.is_relative_to(k) for k in kept):
            kept.append(d)
    return sorted(kept, key=Path.as_posix)


def _kind(frameworks: list[Framework]) -> StackKind:
    if not frameworks:
        return "empty"
    return frameworks[0] if len(frameworks) == 1 else "mixed"
