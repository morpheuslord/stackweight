"""JSON patches (RFC 6902) over an object's data."""

from __future__ import annotations

from typing import Any, Final

from stackweight.parsers.kubernetes.kustomize.data import PatchError, copied

__all__ = ["apply_json_patch"]

_MAX_OPERATIONS: Final = 5_000


def _parts(pointer: object) -> list[str]:
    if not isinstance(pointer, str) or (pointer and not pointer.startswith("/")):
        msg = f"{pointer!r} is not a JSON pointer"
        raise PatchError(msg)
    return [p.replace("~1", "/").replace("~0", "~") for p in pointer.split("/")[1:]]


def _index(items: list[Any], part: str, *, end: bool) -> int:
    if part == "-" and end:
        return len(items)
    if not part.isdigit() or int(part) > len(items) - (0 if end else 1):
        msg = f"there is no item {part} in the list"
        raise PatchError(msg)
    return int(part)


def _get(data: Any, parts: list[str]) -> Any:  # noqa: ANN401
    for part in parts:
        if isinstance(data, dict) and part in data:
            data = data[part]
        elif isinstance(data, list):
            data = data[_index(data, part, end=False)]
        else:
            msg = f"the object has no /{'/'.join(parts)}"
            raise PatchError(msg)
    return data


def _add(data: Any, parts: list[str], value: Any) -> None:  # noqa: ANN401
    holder, last = _get(data, parts[:-1]), parts[-1]
    if isinstance(holder, list):
        holder.insert(_index(holder, last, end=True), value)
    elif isinstance(holder, dict):
        holder[last] = value
    else:
        msg = f"/{'/'.join(parts[:-1])} holds no fields"
        raise PatchError(msg)


def _remove(data: Any, parts: list[str]) -> Any:  # noqa: ANN401
    value = _get(data, parts)
    holder, last = _get(data, parts[:-1]), parts[-1]
    if isinstance(holder, list):
        del holder[int(last)]
    else:
        del holder[last]
    return value


def apply_json_patch(data: dict[str, Any], operations: list[Any]) -> None:
    """Apply ``operations`` to ``data`` in place.

    Raises:
        PatchError: An operation does not fit the object; earlier ones have been applied.
    """
    if len(operations) > _MAX_OPERATIONS:
        msg = f"the patch has more than {_MAX_OPERATIONS} operations"
        raise PatchError(msg)
    for operation in operations:
        if not isinstance(operation, dict):
            msg = "an operation of the patch is not a mapping"
            raise PatchError(msg)
        name, parts = operation.get("op"), _parts(operation.get("path"))
        if not parts:
            msg = "the patch changes the whole object, which is not supported"
            raise PatchError(msg)
        if name == "add":
            _add(data, parts, copied(operation.get("value")))
        elif name == "replace":
            _remove(data, parts)
            _add(data, parts, copied(operation.get("value")))
        elif name == "remove":
            _remove(data, parts)
        elif name in ("move", "copy"):
            source = _parts(operation.get("from"))
            value = _remove(data, source) if name == "move" else copied(_get(data, source))
            _add(data, parts, value)
        elif name == "test":
            if _get(data, parts) != operation.get("value"):
                msg = f"the test of {operation.get('path')} fails"
                raise PatchError(msg)
        else:
            msg = f"{name!r} is not an operation of a JSON patch"
            raise PatchError(msg)
