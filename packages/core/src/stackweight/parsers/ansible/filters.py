"""Ansible's common Jinja filters, reimplemented for the sandbox.

Only these filters and a short list of Jinja's own safe filters are available to templates;
any other filter makes the value ``Unknown``. Filters that can build large values check the
size before building it, and regular expressions run with a time limit.
"""

from __future__ import annotations

import base64
import json
import math
import posixpath
import re
from collections.abc import Callable, Iterable, Iterator, Mapping
from itertools import combinations, islice, permutations, product, zip_longest
from typing import Any

import regex
import yaml

from stackweight.characters import load_json
from stackweight.yamlsafe import YamlLoadError, load_yaml

MAX_FILTER_RESULT = 1_048_576
"""Largest string or list, in characters or items, a filter may build."""

REGEX_TIMEOUT_SECONDS = 0.5
"""Longest a regular expression filter may run."""

WIDE_FORMAT = re.compile(r"[%{][^%{}]*\d{5,}")
"""A format that asks for a very wide field."""


class FilterBlocked(Exception):
    """A filter refused its input, for example because the result would be too large."""


def _bool(value: object) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, int | float):
        return value == 1
    return str(value).lower() in ("yes", "on", "1", "true")


def _split(value: object, sep: str | None = None, maxsplit: int = -1) -> list[str]:
    return str(value).split(sep, maxsplit)


def checked_join(value: Iterable[Any], sep: str = "") -> str:
    """Join like ``str.join``, refusing results over :data:`MAX_FILTER_RESULT`."""
    items = [str(v) for v in value]
    size = sum(len(i) for i in items) + len(str(sep)) * max(len(items) - 1, 0)
    _check_size(size)
    return str(sep).join(items)


def checked_replace(value: object, old: str, new: str, count: int | None = None) -> str:
    """Replace like ``str.replace``, refusing results over :data:`MAX_FILTER_RESULT`."""
    text, old, new = str(value), str(old), str(new)
    hits = text.count(old) if old else len(text) + 1
    if count is not None and count >= 0:
        hits = min(hits, count)
    _check_size(len(text) + hits * max(len(new) - len(old), 0))
    return text.replace(old, new, -1 if count is None else count)


def _combine(*dicts: Any, recursive: bool = False, list_merge: str = "replace") -> dict[str, Any]:  # noqa: ANN401
    result: dict[str, Any] = {}
    for item in _flat_dicts(dicts):
        result = _merge(result, item, recursive, list_merge)
    return result


def _flat_dicts(items: Iterable[Any]) -> list[Mapping[str, Any]]:
    out: list[Mapping[str, Any]] = []
    for item in items:
        if isinstance(item, Mapping):
            out.append(item)
        elif isinstance(item, list | tuple):
            out.extend(_flat_dicts(item))
        else:
            msg = f"combine expects mappings, got {type(item).__name__}"
            raise TypeError(msg)
    return out


def _merge(
    left: Mapping[str, Any], right: Mapping[str, Any], recursive: bool, list_merge: str
) -> dict[str, Any]:
    out = dict(left)
    for key, value in right.items():
        old = out.get(key)
        if recursive and isinstance(old, Mapping) and isinstance(value, Mapping):
            out[key] = _merge(old, value, recursive, list_merge)
        elif isinstance(old, list) and isinstance(value, list) and list_merge != "replace":
            out[key] = _merge_lists(old, value, list_merge)
        else:
            out[key] = value
    return out


def _merge_lists(old: list[Any], new: list[Any], mode: str) -> list[Any]:
    if mode == "append":
        return old + new
    if mode == "prepend":
        return new + old
    if mode == "keep":
        return old
    if mode == "append_rp":
        return [item for item in old if item not in new] + new
    if mode == "prepend_rp":
        return new + [item for item in old if item not in new]
    msg = f"combine: list_merge {mode!r} is not supported"
    raise ValueError(msg)


def _dict2items(
    value: object, key_name: str = "key", value_name: str = "value"
) -> list[dict[str, Any]]:
    if not isinstance(value, Mapping):
        msg = "dict2items expects a mapping"
        raise TypeError(msg)
    return [{key_name: k, value_name: v} for k, v in value.items()]


def _items2dict(
    value: Iterable[Mapping[str, Any]], key_name: str = "key", value_name: str = "value"
) -> dict[str, Any]:
    return {item[key_name]: item[value_name] for item in value}


def _to_json(value: object, **kwargs: Any) -> str:  # noqa: ANN401
    indent = kwargs.get("indent")
    return json.dumps(value, sort_keys=bool(kwargs.get("sort_keys")), indent=indent)


def _to_nice_json(value: object, indent: int = 4) -> str:
    return json.dumps(value, sort_keys=True, indent=min(int(indent), 16))


def _from_json(value: object) -> Any:  # noqa: ANN401
    return load_json(str(value))


def _to_yaml(value: object, **_kwargs: Any) -> str:  # noqa: ANN401
    return str(yaml.safe_dump(value, default_flow_style=None, allow_unicode=True))


def _from_yaml(value: object) -> Any:  # noqa: ANN401
    try:
        return load_yaml(str(value))
    except YamlLoadError as exc:
        raise ValueError(str(exc)) from None


def regex_flags(ignorecase: bool, multiline: bool) -> int:
    """Return the flags of a regular expression."""
    flags = regex.IGNORECASE if ignorecase else 0
    return flags | (regex.MULTILINE if multiline else 0)


def _regex_replace(
    value: object,
    pattern: str = "",
    replacement: str = "",
    ignorecase: bool = False,
    multiline: bool = False,
    count: int = 0,
) -> str:
    text = str(value)
    try:
        compiled = regex.compile(str(pattern), regex_flags(ignorecase, multiline))
        found = len(compiled.findall(text, timeout=REGEX_TIMEOUT_SECONDS))
        _check_size(len(text) + found * len(str(replacement)) * 2)
        result: str = compiled.sub(
            str(replacement), text, count=int(count), timeout=REGEX_TIMEOUT_SECONDS
        )
    except TimeoutError:
        msg = "regular expression took too long"
        raise FilterBlocked(msg) from None
    return result


def _regex_search(
    value: object,
    pattern: str,
    *groups: str,
    ignorecase: bool = False,
    multiline: bool = False,
) -> Any:  # noqa: ANN401
    try:
        flags = regex_flags(ignorecase, multiline)
        match = regex.search(str(pattern), str(value), flags, timeout=REGEX_TIMEOUT_SECONDS)
    except TimeoutError:
        msg = "regular expression took too long"
        raise FilterBlocked(msg) from None
    if match is None:
        return None
    if not groups:
        return match.group(0)
    picked: list[Any] = []
    for group in groups:
        ref = str(group)
        if ref.startswith("\\g<") and ref.endswith(">"):
            picked.append(match.group(ref[3:-1]))
        elif ref.startswith("\\") and ref[1:].isdigit():
            picked.append(match.group(int(ref[1:])))
        else:
            msg = f"regex_search: unknown group reference {ref!r}"
            raise ValueError(msg)
    return picked


def _ternary(value: object, true_val: object, false_val: object, none_val: object = None) -> Any:  # noqa: ANN401
    if value is None and none_val is not None:
        return none_val
    return true_val if value else false_val


def _unique_list(items: Iterable[Any]) -> list[Any]:
    out: list[Any] = []
    for item in items:
        if item not in out:
            out.append(item)
    return out


def _union(a: Iterable[Any], b: Iterable[Any]) -> list[Any]:
    return _unique_list([*a, *b])


def _difference(a: Iterable[Any], b: Iterable[Any]) -> list[Any]:
    other = list(b)
    return _unique_list(x for x in a if x not in other)


def _intersect(a: Iterable[Any], b: Iterable[Any]) -> list[Any]:
    other = list(b)
    return _unique_list(x for x in a if x in other)


def _symmetric_difference(a: Iterable[Any], b: Iterable[Any]) -> list[Any]:
    left, right = list(a), list(b)
    return _unique_list([x for x in left if x not in right] + [x for x in right if x not in left])


def _zip(*lists: Iterable[Any]) -> list[list[Any]]:
    return [list(t) for t in zip(*lists, strict=False)]


def flat(value: Iterable[Any], levels: int | None = None, skip_nulls: bool = True) -> list[Any]:
    """Flatten lists inside a list, as deep as ``levels`` says."""
    out: list[Any] = []
    for item in value:
        if item is None and skip_nulls:
            continue
        if isinstance(item, list | tuple) and (levels is None or levels > 0):
            out.extend(flat(item, None if levels is None else levels - 1, skip_nulls))
        else:
            out.append(item)
    _check_size(len(out))
    return out


def _checked(items: Iterator[Any]) -> list[Any]:
    """Read an iterator that may be long, refusing more than :data:`MAX_FILTER_RESULT`."""
    out = [list(item) for item in islice(items, MAX_FILTER_RESULT + 1)]
    _check_size(len(out))
    return out


def cartesian(*lists: Iterable[Any], repeat: int = 1) -> list[Any]:
    """Return every combination of one item of each list."""
    held = [list(items) for items in lists]
    _check_size(math.prod(len(items) for items in held) ** max(int(repeat), 0))
    return _checked(product(*held, repeat=int(repeat)))


def _groups_of(pick: Callable[..., Iterator[Any]], several: bool) -> Callable[..., list[Any]]:
    def groups(value: Iterable[Any], r: int | None = None) -> list[Any]:
        held = list(value)
        size = len(held) if r is None else int(r)
        count = math.perm(len(held), size) if several else math.comb(len(held), size)
        _check_size(count * max(size, 1))
        return _checked(pick(held, size))

    return groups


def subelements(value: object, path: object, skip_missing: bool = False) -> list[list[Any]]:
    """Pair each item with each entry of a list inside it, as ``with_subelements`` does."""
    items = list(value.values()) if isinstance(value, Mapping) else value
    if not isinstance(items, list):
        msg = "subelements expects a list of mappings"
        raise TypeError(msg)
    names = [str(name) for name in path] if isinstance(path, list) else str(path).split(".")
    out: list[list[Any]] = []
    for item in items:
        inner: Any = item
        for name in names:
            if skip_missing and name not in inner:
                inner = []
                break
            inner = inner[name]
        if not isinstance(inner, list):
            msg = "subelements expects a list inside each item"
            raise TypeError(msg)
        out.extend([item, entry] for entry in inner)
        _check_size(len(out))
    return out


def _extract(item: Any, container: Any, morekeys: object = None) -> Any:  # noqa: ANN401
    more = morekeys if isinstance(morekeys, list) else [] if morekeys is None else [morekeys]
    found = container
    for key in (item, *more):
        found = found[key]
    return found


def _rekey_on_member(value: object, key: str, duplicates: str = "error") -> dict[Any, Any]:
    items = value.values() if isinstance(value, Mapping) else value
    out: dict[Any, Any] = {}
    for item in items if isinstance(items, Iterable) else ():
        if item[key] in out and duplicates != "overwrite":
            msg = f"key {item[key]!r} is not unique"
            raise ValueError(msg)
        out[item[key]] = item
    return out


_SIZES = {unit: 1 << (10 * n) for n, unit in enumerate("BKMGTPEZY")}
_SIZE = re.compile(r"\s*(\d+(?:\.\d+)?)\s*([A-Za-z]?)([A-Za-z]*)\s*")


def _human_to_bytes(value: object, default_unit: str | None = None, isbits: bool = False) -> int:
    match = _SIZE.fullmatch(str(value))
    unit = (match.group(2) or default_unit or "B")[:1].upper() if match else ""
    if match is None or unit not in _SIZES or (match.group(3) not in ("", "b" if isbits else "B")):
        msg = f"human_to_bytes: {value!r} is not a size"
        raise ValueError(msg)
    return round(float(match.group(1)) * _SIZES[unit])


def _format(value: object, *args: object, **kwargs: object) -> str:
    if WIDE_FORMAT.search(str(value)):
        msg = "format width too large"
        raise FilterBlocked(msg)
    return str(value) % (kwargs or args)


def _regex_findall(
    value: object, pattern: str, multiline: bool = False, ignorecase: bool = False
) -> list[Any]:
    try:
        found = regex.findall(
            str(pattern),
            str(value),
            regex_flags(ignorecase, multiline),
            timeout=REGEX_TIMEOUT_SECONDS,
        )
    except TimeoutError:
        msg = "regular expression took too long"
        raise FilterBlocked(msg) from None
    return [list(item) if isinstance(item, tuple) else item for item in found]


def _root(value: float, base: float = 2) -> float:
    return math.sqrt(value) if base == 2 else math.pow(value, 1.0 / float(base))


def _path_join(value: object) -> str:
    parts = value if isinstance(value, list) else [value]
    return posixpath.join(*map(str, parts))


def _check_size(size: int | float) -> None:
    if not math.isfinite(size) or size > MAX_FILTER_RESULT:
        msg = f"result larger than {MAX_FILTER_RESULT}"
        raise FilterBlocked(msg)


ANSIBLE_FILTERS: dict[str, Callable[..., Any]] = {
    "bool": _bool,
    "split": _split,
    "join": checked_join,
    "replace": checked_replace,
    "combine": _combine,
    "dict2items": _dict2items,
    "items2dict": _items2dict,
    "to_json": _to_json,
    "to_nice_json": _to_nice_json,
    "from_json": _from_json,
    "to_yaml": _to_yaml,
    "to_nice_yaml": _to_yaml,
    "from_yaml": _from_yaml,
    "regex_replace": _regex_replace,
    "regex_search": _regex_search,
    "ternary": _ternary,
    "union": _union,
    "difference": _difference,
    "intersect": _intersect,
    "symmetric_difference": _symmetric_difference,
    "zip": _zip,
    "zip_longest": lambda *lists, fillvalue=None: _checked(
        zip_longest(*lists, fillvalue=fillvalue)
    ),
    "product": cartesian,
    "permutations": _groups_of(permutations, True),
    "combinations": _groups_of(combinations, False),
    "subelements": subelements,
    "extract": _extract,
    "rekey_on_member": _rekey_on_member,
    "human_to_bytes": _human_to_bytes,
    "format": _format,
    "regex_findall": _regex_findall,
    "regex_escape": lambda value: re.escape(str(value)),
    "log": lambda value, base=math.e: math.log10(value) if base == 10 else math.log(value, base),
    "pow": math.pow,
    "root": _root,
    "b64encode": lambda value: base64.b64encode(str(value).encode()).decode(),
    "b64decode": lambda value: base64.b64decode(str(value)).decode(),
    "path_join": _path_join,
    "splitext": lambda value: list(posixpath.splitext(str(value))),
    "flatten": flat,
    "basename": lambda value: posixpath.basename(str(value)),
    "dirname": lambda value: posixpath.dirname(str(value)),
}
"""Filters reimplemented from Ansible, by name."""

JINJA_FILTERS = frozenset(
    {
        "abs", "batch", "capitalize", "count", "d", "default", "dictsort", "first", "float",
        "groupby", "int", "items", "last", "length", "list", "lower", "map", "max", "min", "reject",
        "rejectattr", "reverse", "round", "select", "selectattr", "slice", "sort", "string", "sum",
        "title", "trim", "unique", "upper", "attr", "mandatory",
    }
)  # fmt: skip
"""Jinja's own filters kept in the sandbox; ``mandatory`` is added by the templar."""

LAZY_FILTERS = frozenset({"default", "d", "ternary", "mandatory"})
"""Filters that may receive an unknown or undefined argument without failing."""

HOLDING_FILTERS = frozenset(
    {
        "batch", "combine", "dict2items", "extract", "first", "flatten", "items", "items2dict",
        "last", "length", "count", "list", "map", "product", "reject", "rejectattr", "reverse",
        "select", "selectattr", "slice", "subelements", "zip", "zip_longest",
    }
)  # fmt: skip
"""Filters that move the items of a list or mapping without a look at them.

An item that is not known stays one item: the ids of three subnets are three, before they exist.
"""
