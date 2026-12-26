"""Environments that have a root of their own: ``environments/prod``, ``overlays/staging``."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path

from stackweight.environments.found import Found, Place
from stackweight.environments.names import folder_environment, is_known, matches
from stackweight.models.parsed_stack import Framework

__all__ = ["folder_environments", "roots_of"]


def _split(root: Path) -> tuple[tuple[str, ...], str] | None:
    """Return a root's path without the folder of its environment, and that folder's name."""
    parts = root.parts
    found = folder_environment(parts)
    if found is None:
        return None
    at, name = found
    return (*parts[:at], "*", *parts[at + 1 :]), name


def folder_environments(roots: Mapping[Framework, Sequence[Path]]) -> list[Found]:
    """Return an environment for each root in a folder named after one."""
    out = []
    for framework, paths in roots.items():
        for root in paths:
            found = _split(root)
            if found is not None:
                place = Place(framework, root.as_posix())
                out.append(Found(found[1], place, (root.as_posix(),), "folder", current=True))
    return out


def roots_of(roots: Mapping[Framework, Sequence[Path]], wanted: str) -> dict[Framework, list[Path]]:
    """Return the roots to read for one environment: its own, and those that are of none.

    ``overlays/eu`` beside ``overlays/us`` is left alone when neither has the wanted name, because
    nothing says that they are environments. A usual name (``staging``) is one anywhere.
    """
    out: dict[Framework, list[Path]] = {}
    for framework, paths in roots.items():
        split = {p: _split(p) for p in paths}
        has = {s[0] for s in split.values() if s is not None and matches(s[1], wanted)}
        kept = []
        for path in paths:
            found = split[path]
            if found is not None and not matches(found[1], wanted):
                other = found[0] in has or is_known(found[1])
            else:
                other = False
            if not other:
                kept.append(path)
        if kept:
            out[framework] = kept
    return out
