"""What differs between two load definitions or scenarios, one part at a time."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any, Final

from stackweight.history.model import AttributeChange
from stackweight.history.words import join, shown
from stackweight.models.values import JSONValue
from stackweight.scenario.model import Scenario

__all__ = [
    "changed_units",
    "only_unit",
    "said",
    "said_load",
    "scenario_changes",
    "take_unit",
    "unit_title",
    "yaml_changes",
]

type Unit = tuple[str, str | None]
"""A section of a definition, and the name of one entry in it when it has named entries."""


_OF_ACTION: Final = re.compile(r"^actions\.([^.\[]+)\.(?:request\.)?(?=.)")
_MANY: Final = 10_000


def said(change: AttributeChange) -> str:
    """Return a changed setting as text: its name, what it was and what it is."""
    name = _OF_ACTION.sub(r"\1 ", change.name.removeprefix("placement."))
    before, after = change.before, change.after
    if isinstance(before, list) and isinstance(after, list):
        gone = [_entry(x) for x in before if x not in after]
        new = [_entry(x) for x in after if x not in before]
        if gone or new:
            parts = [f"without {join(gone[:3])}"] if gone else []
            parts += [f"with {join(new[:3])}"] if new else []
            return f"{name}: {', now '.join(parts) if len(parts) > 1 else parts[0]}"
    return f"{name}: {shown(before)} to {shown(after)}"


def said_load(changes: Sequence[AttributeChange]) -> str:
    """Return the first changes of a load definition as text, large numbers with separators."""
    out = []
    for change in changes[:3]:
        before, after = change.before, change.after
        if _is_number(before) and _is_number(after):
            out.append(f"{said_name(change)}: {_figure(before)} to {_figure(after)}")
        else:
            out.append(said(change))
    return "; ".join(out)


def said_name(change: AttributeChange) -> str:
    """Return the name of a changed setting of a load definition."""
    return _OF_ACTION.sub(r"\1 ", change.name)


def _is_number(value: JSONValue) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _figure(value: JSONValue) -> str:
    large = isinstance(value, int | float) and abs(value) >= _MANY and value == int(value)
    return f"{value:,.0f}" if large else shown(value)


def _entry(value: JSONValue) -> str:
    """Return an entry of a list in a few words: a step's name, or what it uses."""
    if not isinstance(value, dict):
        return shown(value)
    label = value.get("label")
    if isinstance(label, str):
        return shown(label)
    used = value.get("to") or value.get("target") or value.get("action")
    kind = value.get("do") or value.get("op")
    words = [str(kind).replace("_", " ")] if kind else []
    if isinstance(used, str):
        words.append(f"on {used}" if kind else used)
    return shown(" ".join(words)) if words else shown(value)


def scenario_changes(a: Scenario, b: Scenario) -> list[AttributeChange]:
    """Return the settings two scenarios give in different ways."""
    skip = {"name", "version", "is_baseline"}
    one, two = (s.model_dump(mode="json", exclude=skip) for s in (a, b))
    return yaml_changes(one, two)


def yaml_changes(a: Any, b: Any, path: str = "") -> list[AttributeChange]:  # noqa: ANN401
    """Return the leaves that differ between two pieces of YAML."""
    if a == b:
        return []
    if isinstance(a, dict) and isinstance(b, dict):
        out: list[AttributeChange] = []
        for key in dict.fromkeys((*a, *b)):
            inner = f"{path}.{key}" if path else str(key)
            out += yaml_changes(a.get(key), b.get(key), inner)
        return out
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        return [
            c
            for i, (x, y) in enumerate(zip(a, b, strict=True))
            for c in yaml_changes(x, y, f"{path}[{i}]")
        ]
    name = path.removesuffix(".value").removeprefix("drivers.")
    return [AttributeChange(name=name, before=a, after=b)]


def changed_units(a: dict[str, Any], b: dict[str, Any]) -> list[Unit]:
    """Return the parts of a definition that differ: a driver, an action, or a whole section."""
    out: list[Unit] = []
    for section in dict.fromkeys((*a, *b)):
        x, y = a.get(section), b.get(section)
        if x == y:
            continue
        named = section in ("drivers", "actions", "services")
        if named and isinstance(x or {}, dict) and isinstance(y or {}, dict):
            x, y = x or {}, y or {}
            out += [(section, k) for k in dict.fromkeys((*x, *y)) if x.get(k) != y.get(k)]
        else:
            out.append((section, None))
    order = {"drivers": 0, "services": 1, "relations": 2, "actions": 3}
    return sorted(out, key=lambda u: order.get(u[0], 4))


def only_unit(data: dict[str, Any], unit: Unit) -> dict[str, Any]:
    """Return a definition that holds one part of ``data`` and nothing else."""
    section, key = unit
    value = data.get(section)
    if key is None:
        return {section: value}
    return {section: {key: (value or {}).get(key)}}


def take_unit(a: dict[str, Any], b: dict[str, Any], unit: Unit) -> None:
    """Set one part of ``a`` to what it is in ``b``."""
    section, key = unit
    if key is None:
        if section in b:
            a[section] = b[section]
        else:
            a.pop(section, None)
        return
    inner = a[section] = dict(a.get(section) or {})
    if key in (b.get(section) or {}):
        inner[key] = b[section][key]
    else:
        inner.pop(key, None)


def unit_title(unit: Unit, changes: Sequence[AttributeChange] = ()) -> str:
    """Return the name of a part as a heading: "More users" for a driver that grew."""
    section, key = unit
    if section == "drivers" and key and len(changes) == 1:
        before, after = changes[0].before, changes[0].after
        if isinstance(before, int | float) and isinstance(after, int | float):
            return f"{'More' if after > before else 'Fewer'} {key.replace('_', ' ')}"
    return key.replace("_", " ").capitalize() if key else section.replace("_", " ").capitalize()
