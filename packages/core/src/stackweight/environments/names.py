"""What environments are called, and how their names are read from files and folders.

``prod.tfvars``, ``values-production.yaml`` and ``overlays/prd`` belong to the same environment, so
the usual short and long names stand for each other.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterable, Sequence
from typing import Final

__all__ = [
    "ENVIRONMENT_FOLDERS",
    "SHARED",
    "canonical",
    "folder_environment",
    "is_known",
    "known_word",
    "left_of",
    "main_first",
    "matches",
    "spread",
    "words_of",
]

_ALIKE: Final[tuple[tuple[str, ...], ...]] = (
    ("prod", "production", "prd"),
    ("staging", "stage", "stg", "staging-env"),
    ("dev", "development", "develop"),
    ("test", "testing", "tst"),
    ("preprod", "pre-prod", "preproduction", "pre-production"),
    ("sandbox", "sbx"),
    ("integration", "int"),
    ("uat", "acceptance", "acc"),
    ("performance", "perf"),
    ("nonprod", "non-prod", "nonproduction"),
    *((name,) for name in ("qa", "demo", "local", "dr", "beta", "canary", "preview", "ci")),
)
_CANONICAL: Final = {name: names[0] for names in _ALIKE for name in names}
_ORDER: Final = {names[0]: n for n, names in enumerate(_ALIKE)}

ENVIRONMENT_FOLDERS: Final = frozenset(
    {"env", "envs", "environment", "environments", "overlays", "stages", "workspaces", "live"}
)
"""Folders whose own folders are environments."""
SHARED: Final = frozenset({"common", "shared", "global", "globals", "base", "all"})
"""Names of value files that every environment is deployed with."""
_NOT_ONE: Final = frozenset(
    {"example", "examples", "sample", "samples", "template", "dist", "default", "defaults"}
    | {"secret", "secrets", "schema"}
)
_CUT: Final = re.compile(r"[-_.\s]+")
_CAMEL: Final = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")


def canonical(name: str) -> str:
    """Return the one spelling that stands for every way to write an environment's name."""
    plain = _CUT.sub("-", name.strip().lower()).strip("-")
    return _CANONICAL.get(plain, plain)


def is_known(name: str) -> bool:
    """Whether a word is one of the names people give environments."""
    return canonical(name) in _ORDER


def matches(name: str, wanted: str) -> bool:
    """Whether two names mean the same environment."""
    return canonical(name) == canonical(wanted)


def main_first(name: str) -> tuple[int, str]:
    """Order names: production first, then the other usual ones, then by name."""
    return _ORDER.get(canonical(name), len(_ORDER)), name


def words_of(text: str) -> list[str]:
    """Split ``ShopStack-prod`` into its words."""
    return [w for part in _CUT.split(text) for w in _CAMEL.split(part) if w]


def known_word(text: str) -> str | None:
    """Return the one word of a name that is an environment's, or ``None``."""
    found = [w for w in words_of(text) if is_known(w)]
    return found[0] if len({canonical(w) for w in found}) == 1 else None


def left_of(stem: str, noise: Collection[str]) -> str | None:
    """Return what a file's name says besides the words in ``noise``: its environment.

    ``None`` when nothing is left, or when it is an example or a file of secrets.
    """
    kept = [w for w in _CUT.split(stem) if w and w.lower() not in noise]
    if not kept or any(w.lower() in _NOT_ONE for w in kept):
        return None
    return "-".join(kept)


def folder_environment(folders: Sequence[str]) -> tuple[int, str] | None:
    """Return which folder of a path is an environment's, and its name.

    The last one with a usual name counts; without any, the one in a folder of environments.
    """
    for at in range(len(folders) - 1, -1, -1):
        if is_known(folders[at]):
            return at, folders[at]
    for at in range(len(folders) - 1, 0, -1):
        if folders[at - 1].lower() in ENVIRONMENT_FOLDERS and folders[at].lower() not in _PLAIN:
            return at, folders[at]
    return None


_PLAIN: Final = ENVIRONMENT_FOLDERS | SHARED | _NOT_ONE | {"modules", "components"}


def spread(names: Iterable[str]) -> list[str]:
    """Return each environment once, production first.

    Where it is written in several ways, the most usual one of them is returned.
    """
    seen: dict[str, str] = {}
    for name in names:
        short = canonical(name)
        if short not in seen or name == short:
            seen[short] = name
    return sorted(seen.values(), key=main_first)
