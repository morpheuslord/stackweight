"""Telling which files changed since a version was recorded, without reading the system again.

As git's index does: a file whose size and time are the same is the same; any other is hashed.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Final

from stackweight.repo.errors import Damaged
from stackweight.repo.files import read_bytes, write_atomic
from stackweight.repo.project import FOLDER, Project, Repository

__all__ = ["CODE_SUFFIXES", "Index", "code_files", "look"]

CODE_SUFFIXES: Final = (
    *(".tf", ".tfvars", ".json", ".yaml", ".yml", ".bicep", ".bicepparam", ".template", ".tpl"),
    *(".j2", ".cfg", ".ini", ".hcl"),
)
_SKIPPED: Final = frozenset({".git", ".hg", ".svn", FOLDER, ".terraform", "node_modules"})
_KEPT: Final = 20
"""Versions whose files are remembered."""


@dataclass(slots=True)
class Index:
    """What the files looked like.

    Attributes:
        stat: Size, time and hash of each file when it was last looked at.
        at: The hash of every file at each version recorded or scanned here.
        switched: Deployments the last scan found in another framework.
    """

    stat: dict[str, tuple[int, int, str]] = field(default_factory=dict)
    at: dict[str, dict[str, str]] = field(default_factory=dict)
    switched: list[str] = field(default_factory=list)

    @classmethod
    def read(cls, path: Path) -> Index:
        """Return the index on disk. It is only a memory: a broken one starts over."""
        with contextlib.suppress(ValueError, KeyError, TypeError, AttributeError, Damaged):
            raw = read_bytes(path)
            if raw is not None:
                data = json.loads(raw)
                return cls(
                    stat={k: (v[0], v[1], v[2]) for k, v in data["stat"].items()},
                    at={k: dict(v) for k, v in data["at"].items()},
                    switched=[str(s) for s in data.get("switched", [])],
                )
        return cls()

    def write(self, path: Path) -> None:
        """Save the index."""
        body = {"stat": self.stat, "at": self.at, "switched": self.switched}
        write_atomic(path, json.dumps(body, separators=(",", ":")).encode("utf-8"), durable=False)

    def remember(self, commit: str, files: dict[str, str]) -> None:
        """Keep what the files were at a version; the oldest ones are dropped."""
        self.at.pop(commit, None)
        self.at[commit] = files
        for old in list(self.at)[:-_KEPT]:
            del self.at[old]

    def changed(self, commit: str, files: dict[str, str]) -> dict[str, str] | None:
        """Return ``new``, ``changed`` or ``deleted`` by file, or None when nothing is known."""
        then = self.at.get(commit)
        if then is None:
            return None
        out = {f: "changed" if f in then else "new" for f, h in files.items() if then.get(f) != h}
        out.update({f: "deleted" for f in then if f not in files})
        return dict(sorted(out.items()))


def _walk(folder: Path) -> Iterator[os.DirEntry[str]]:
    waiting = [str(folder)]
    while waiting:
        try:
            with os.scandir(waiting.pop()) as entries:
                for entry in entries:
                    if entry.is_dir(follow_symlinks=False):
                        if entry.name not in _SKIPPED:
                            waiting.append(entry.path)
                    elif entry.name.endswith(CODE_SUFFIXES) and entry.is_file(
                        follow_symlinks=False
                    ):
                        yield entry
        except OSError:
            continue  # a folder this user may not read


def code_files(repo: Repository, project: Project) -> dict[str, tuple[Path, os.stat_result]]:
    """Return the files a scan may read, by their path relative to the project."""
    out: dict[str, tuple[Path, os.stat_result]] = {}
    outside = [
        (repo.root / d.root, d.root) for d in project.deployments if not repo.is_inside(d.root)
    ]
    for folder, prefix in ((repo.root, ""), *outside):
        base = str(folder)
        for entry in _walk(folder) if folder.is_dir() else ():
            rel = entry.path[len(base) + 1 :].replace(os.sep, "/")
            name = f"{prefix}/{rel}" if prefix else rel
            with contextlib.suppress(OSError):
                out[name] = Path(entry.path), entry.stat(follow_symlinks=False)
    load = repo.load_path(project)
    with contextlib.suppress(OSError):
        out[repo.shown(load)] = load, load.stat()
    return out


def look(repo: Repository, project: Project, index: Index) -> dict[str, str]:
    """Return the hash of every file, reading only those that look different.

    What was found is kept in ``index.stat`` for the next time.
    """
    out: dict[str, str] = {}
    stat: dict[str, tuple[int, int, str]] = {}
    for name, (path, found) in code_files(repo, project).items():
        old = index.stat.get(name)
        if old is not None and old[:2] == (found.st_size, found.st_mtime_ns):
            stat[name], out[name] = old, old[2]
            continue
        try:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
        except OSError:
            continue
        stat[name] = (found.st_size, found.st_mtime_ns, digest)
        out[name] = digest
    index.stat = stat
    return out
