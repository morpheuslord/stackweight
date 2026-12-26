"""Copy values from one object's field to others: ``replacements`` and the older ``vars``."""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from typing import Any, Final

from stackweight.kubernetes.pods import as_list
from stackweight.parsers.kubernetes.documents import plain_scalar
from stackweight.parsers.kubernetes.kustomize.data import PatchError, copied, each_text
from stackweight.parsers.kubernetes.kustomize.entries import Entry, Selector

__all__ = ["apply_replacements", "apply_vars", "read_vars"]

_PATH: Final = re.compile(r"\[[^\]]*\]|(?:\\.|[^.\\\[])+")
_VAR: Final = re.compile(r"\$\(([A-Za-z0-9_.-]+)\)")
_MAX_FIELDS: Final = 10_000


def _split(path: object) -> list[str]:
    if not isinstance(path, str) or not path:
        msg = "a replacement has no field path"
        raise PatchError(msg)
    return [p if p.startswith("[") else re.sub(r"\\(.)", r"\1", p) for p in _PATH.findall(path)]


def _next(holder: Any, part: str, *, create: bool) -> list[tuple[Any, Any]]:  # noqa: ANN401
    """Return the ``(holder, key)`` pairs that one part of a path names."""
    if part == "*":
        keys = range(len(holder)) if isinstance(holder, list) else ()
        return [(holder, i) for i in keys]
    if part.startswith("["):
        name, by_field, value = part[1:-1].partition("=")
        if not by_field and name.isdigit():
            part, name = name, ""
            size = len(holder) if isinstance(holder, list) else 0
            return [(holder, int(part))] if int(part) < size else []
        found = [
            (holder, i)
            for i, item in enumerate(holder if isinstance(holder, list) else ())
            if (str(item.get(name)) if isinstance(item, dict) and name else str(item)) == value
        ]
        if not found and create and isinstance(holder, list):
            holder.append({name: value})
            return [(holder, len(holder) - 1)]
        return found
    if isinstance(holder, list):
        return [(holder, int(part))] if part.isdigit() and int(part) < len(holder) else []
    if isinstance(holder, dict) and (part in holder or create):
        return [(holder, part)]
    return []


def _find(data: dict[str, Any], path: object, *, create: bool = False) -> list[tuple[Any, Any]]:
    """Return where a path leads, as ``(holder, key)`` pairs."""
    places: list[tuple[Any, Any]] = [({"": data}, "")]
    parts = _split(path)
    for number, part in enumerate(parts):
        out: list[tuple[Any, Any]] = []
        for holder, key in places:
            value = holder[key]
            if value is None and create:
                value = holder[key] = [] if part.startswith("[") else {}
            out += _next(value, part, create=create)
            if len(out) > _MAX_FIELDS:
                msg = f"the path {path} leads to too many fields"
                raise PatchError(msg)
        if number < len(parts) - 1:
            for holder, key in out:
                if isinstance(holder, dict) and key not in holder:
                    holder[key] = [] if parts[number + 1].startswith("[") else {}
        places = out
    return places


def _cut(value: object, options: Mapping[str, Any]) -> object:
    delimiter = options.get("delimiter")
    if not isinstance(delimiter, str) or not delimiter:
        return value
    parts, index = str(value).split(delimiter), options.get("index") or 0
    if not isinstance(index, int) or not 0 <= index < len(parts):
        msg = f"the source has no part {index}"
        raise PatchError(msg)
    return parts[index]


def _write(holder: Any, key: Any, value: object, options: Mapping[str, Any]) -> None:  # noqa: ANN401
    delimiter = options.get("delimiter")
    if isinstance(delimiter, str) and delimiter and isinstance(holder, dict) and key in holder:
        parts, index = str(holder[key]).split(delimiter), options.get("index") or 0
        index = index if isinstance(index, int) else 0
        if index < 0:
            parts.insert(0, str(value))
        elif index >= len(parts):
            parts.append(str(value))
        else:
            parts[index] = str(value)
        value = delimiter.join(parts)
    old = holder[key] if isinstance(holder, list) else holder.get(key)
    holder[key] = copied(_as_before(value, old))


def _as_before(value: object, old: object) -> object:
    """Return ``value`` with the kind of what it replaces, as ``kustomize`` keeps it.

    A ConfigMap holds texts only, and its ``"3"`` becomes the number of replicas.
    """
    if isinstance(value, dict | list) or isinstance(old, dict | list) or value is None:
        return value
    if isinstance(old, str):
        return ("true" if value else "false") if isinstance(value, bool) else str(value)
    return plain_scalar(value) if isinstance(value, str) else value


def _source(entries: list[Entry], rule: Mapping[str, Any]) -> object:
    source = rule.get("source")
    if not isinstance(source, dict):
        if "sourceValue" in rule:
            return rule["sourceValue"]
        msg = "a replacement has no source"
        raise PatchError(msg)
    found = Selector(source, exact=True).of(entries)
    if len(found) != 1:
        msg = f"the source of a replacement selects {len(found)} objects, not one"
        raise PatchError(msg)
    places = _find(found[0].data, source.get("fieldPath") or "metadata.name")
    if not places or (isinstance(places[0][0], dict) and places[0][1] not in places[0][0]):
        msg = f"{found[0].kind} {found[0].name} has no field {source.get('fieldPath')}"
        raise PatchError(msg)
    options = source.get("options")
    return _cut(places[0][0][places[0][1]], options if isinstance(options, dict) else {})


def _replace(entries: list[Entry], rule: Mapping[str, Any]) -> None:
    value = _source(entries, rule)
    for target in as_list(rule.get("targets")):
        if not isinstance(target, dict) or not isinstance(target.get("select"), dict):
            msg = "a target of a replacement selects nothing"
            raise PatchError(msg)
        found = Selector(target["select"]).of(entries)
        for reject in as_list(target.get("reject")):
            if isinstance(reject, dict):
                without = Selector(reject)
                found = [e for e in found if not without.matches(e)]
        given = target.get("options")
        options = given if isinstance(given, dict) else {}
        for path in as_list(target.get("fieldPaths")) or ["metadata.name"]:
            for entry in found:
                for holder, key in _find(entry.data, path, create=options.get("create") is True):
                    _write(holder, key, value, options)


def apply_replacements(entries: list[Entry], rules: object, warn: Callable[[str], None]) -> None:
    """Apply each rule; one that does not fit is passed to ``warn`` and skipped."""
    for rule in rules if isinstance(rules, list) else []:
        if not isinstance(rule, dict):
            continue
        try:
            _replace(entries, rule)
        except PatchError as exc:
            warn(f"a replacement was not applied: {exc}")


def read_vars(
    entries: list[Entry], rules: object, warn: Callable[[str], None]
) -> dict[str, object]:
    """Return the values of a kustomization's ``vars``, looked up among ``entries``."""
    values: dict[str, object] = {}
    for rule in rules if isinstance(rules, list) else []:
        if not isinstance(rule, dict) or not isinstance(rule.get("objref"), dict):
            continue
        field = rule.get("fieldref")
        path = field.get("fieldpath") if isinstance(field, dict) else None
        try:
            value = _source(
                entries, {"source": {**rule["objref"], "fieldPath": path or "metadata.name"}}
            )
        except PatchError as exc:
            warn(f"the variable {rule.get('name')} was not filled in: {exc}")
        else:
            values[str(rule.get("name"))] = value
    return values


def apply_vars(entries: list[Entry], values: Mapping[str, object]) -> None:
    """Fill in ``$(NAME)`` texts."""
    if not values:
        return

    def fill(text: str) -> object:
        if "$(" not in text:
            return text
        whole = _VAR.fullmatch(text)
        if whole is not None:
            return values.get(whole[1], text)  # a number stays a number
        return _VAR.sub(lambda m: str(values.get(m[1], m[0])), text)

    for entry in entries:
        for key, value in entry.data.items():
            if key not in ("apiVersion", "kind", "metadata"):
                entry.data[key] = each_text(value, fill)
        for key in ("labels", "annotations"):
            if key in entry.metadata:
                entry.metadata[key] = each_text(entry.metadata[key], fill)
