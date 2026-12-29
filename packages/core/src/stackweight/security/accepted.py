"""The list of problems that somebody leaves as they are, as a file next to the code."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Final

import yaml
from pydantic import TypeAdapter, ValidationError

from stackweight.errors import StackweightError
from stackweight.security.model import Accepted, SecurityMap, SecurityProblem
from stackweight.yamlsafe import YamlLoadError, load_yaml

__all__ = ["ACCEPTED_FILE", "AcceptedError", "accept", "read_accepted", "write_accepted"]

ACCEPTED_FILE: Final = "security-accepted.yaml"
_LIST: Final = TypeAdapter(list[Accepted])
_HEAD: Final = (
    "# Problems of the security map that may stay as they are, and why. One that changes, or\n"
    "# whose day is over, is a problem again. Written by: stackweight security --accept\n"
)


class AcceptedError(StackweightError):
    """The list cannot be read, or what is to go on it is not there."""


def read_accepted(path: Path) -> list[Accepted]:
    """Return the list of a file; nothing when there is none.

    Raises:
        AcceptedError: It is no such list.
    """
    if not path.exists():
        return []
    try:
        held = load_yaml(path.read_text(encoding="utf-8"))
        return _LIST.validate_python(held or [], strict=False)
    except (OSError, UnicodeDecodeError, YamlLoadError) as exc:
        msg = f"{path} can't be read: {exc}"
        raise AcceptedError(msg) from None
    except ValidationError as exc:
        first = exc.errors(include_url=False, include_input=False)[0]
        where = ".".join(str(p) for p in first["loc"]) or "it"
        msg = f"{path} is no list of accepted problems: {where}: {first['msg']}"
        raise AcceptedError(msg) from None


def write_accepted(path: Path, held: Sequence[Accepted]) -> None:
    """Write the list to a file, in the order of the keys."""
    rows = [a.model_dump(exclude_none=True) for a in sorted(held, key=lambda a: a.key)]
    text = yaml.safe_dump(rows, sort_keys=False, allow_unicode=True, width=100)
    path.write_text(_HEAD + text, encoding="utf-8")


def accept(
    found: SecurityMap, what: str, reason: str, until: date | None, held: Sequence[Accepted]
) -> list[Accepted]:
    """Return the list with one more problem on it.

    Args:
        found: The map.
        what: The problem's key, or a resource that one problem is about.
        reason: Why it may stay.
        until: The last day on which it may.
        held: The list so far.

    Raises:
        AcceptedError: No problem is about it, or several are, or the day is over.
    """
    if until is not None and until < datetime.now(UTC).date():
        msg = f"{until.isoformat()} is over already"
        raise AcceptedError(msg)
    rows = [*found.problems, *(a.problem for a in found.accepted)]
    rows = [p for p in rows if p.action != "fine"]
    fit = [p for p in rows if p.key == what] or [p for p in rows if _is_about(p, what)]
    if not fit:
        msg = f"there is no problem with {what}"
        raise AcceptedError(msg)
    if len(fit) > 1:
        lines = "\n".join(f"  {p.key}: {p.title}" for p in fit)
        msg = f"there are {len(fit)} problems with {what}. Name one of these instead:\n{lines}"
        raise AcceptedError(msg)
    [one] = fit
    try:
        new = Accepted(key=one.key, title=one.title, action=one.action, reason=reason, until=until)
    except ValidationError:
        msg = "the reason has to say something, in at most 500 characters"
        raise AcceptedError(msg) from None
    return [*(a for a in held if a.key != one.key), new]


def _is_about(problem: SecurityProblem, what: str) -> bool:
    return what in problem.resources or what in problem.names
