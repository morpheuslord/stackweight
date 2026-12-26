"""Environments of Helm charts: the values files that go over a chart's own."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path, PurePosixPath
from typing import Final

from stackweight.environments.found import (
    Found,
    Place,
    beside,
    folders_of,
    named_files,
    nearest,
    with_shared,
)
from stackweight.environments.names import (
    ENVIRONMENT_FOLDERS,
    SHARED,
    folder_environment,
    is_known,
    left_of,
    words_of,
)
from stackweight.ingest.tree import Tree

__all__ = ["helm_environments"]

_YAML: Final = (".yaml", ".yml")
_NOISE: Final = frozenset({"values", "value", "helm", "chart", "override", "overrides"})
_SKIPPED: Final = frozenset({"templates", "charts", "crds", "ci", "tests"})


def _is_values(path: PurePosixPath, *, in_chart: bool) -> bool:
    """Whether a YAML file's name or folder says that it holds values for a chart."""
    if "values" in words_of(path.stem.lower()):
        return True
    folders = [f.lower() for f in path.parts[:-1]]
    if "values" in folders:
        return True
    return in_chart and bool(ENVIRONMENT_FOLDERS & set(folders[-2:]))


def helm_environments(tree: Tree, roots: Sequence[str]) -> list[Found]:
    """Return the environments of the charts among the Kubernetes roots in ``roots``."""
    every = {f.as_posix() for f in tree.every()}
    charts = [r for r in roots if (f"{r}/Chart.yaml" if r != "." else "Chart.yaml") in every]
    if not charts:
        return []
    homes = set(charts)
    out: list[Found] = []
    shared: dict[Place, list[str]] = {}
    for file in named_files(tree, *_YAML):
        path = PurePosixPath(file)
        home = nearest(file, homes)
        rest = folders_of(file) if home in (None, ".") else path.relative_to(str(home)).parts[:-1]
        if home is not None and (_SKIPPED & set(rest) or (not rest and path.stem == "values")):
            continue
        if not _is_values(PurePosixPath(*rest, path.name), in_chart=home is not None):
            continue
        noise = _NOISE | {w for c in charts for w in (Path(c).name, *words_of(Path(c).name))}
        own = left_of(path.stem, noise)
        by_folder = folder_environment(rest)
        name = own if own is not None and (is_known(own) or by_folder is None) else None
        name = name or (by_folder[1] if by_folder is not None else None)
        for root in [home] if home is not None else beside(file, charts):
            if name is None:
                continue
            if name.lower() in SHARED:
                shared.setdefault(Place("kubernetes", root), []).append(file)
            else:
                out.append(Found(name, Place("kubernetes", root), (file,)))
    return with_shared(out, shared)
