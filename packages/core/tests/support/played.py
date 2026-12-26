"""Play a load on files of code, as ``stackweight load`` does."""

from __future__ import annotations

from pathlib import Path

import yaml

from stackweight.parsers.base import ParseOptions
from stackweight.parsers.registry import parse_stack
from stackweight.timeline.result import PoolSeries, Timeline
from support.divided import evaluated

__all__ = ["play", "pool_of"]


def play(folder: Path, files: dict[str, str] | str, definition: str) -> Timeline:
    """Write the files, or one manifest, and return the played load."""
    given = {"app.yaml": files} if isinstance(files, str) else files
    for name, text in given.items():
        path = folder / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    found = evaluated(parse_stack(folder, ParseOptions()), yaml.safe_load(definition)).timeline
    assert found is not None
    return found


def pool_of(timeline: Timeline, name: str) -> PoolSeries:
    """Return the group whose address ends with ``name``."""
    return next(p for p in timeline.pools if p.address.endswith(name))
