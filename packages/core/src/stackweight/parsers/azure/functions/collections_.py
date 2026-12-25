"""Functions on arrays and objects, and those that take a string as well."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Final

from stackweight.parsers.azure.blanks import Blank, EvalError, LimitReached, has_token, key_of
from stackweight.parsers.azure.evaluator import MISSING, Evaluator, get_member
from stackweight.parsers.azure.functions.base import Registry, number, reject, string
from stackweight.parsers.azure.functions.text import UNIQUE_LENGTH
from stackweight.parsers.azure.limits import MAX_ITEMS, MAX_RANGE, MAX_VALUE_DEPTH

FUNCTIONS: Final = Registry()


@FUNCTIONS.add("array", 1, blanks="inside")
def _array(_ev: Evaluator, args: list[Any]) -> list[Any]:
    return args[0] if isinstance(args[0], list) else [args[0]]


@FUNCTIONS.add("createArray", 0, None, blanks="any")
def _create_array(_ev: Evaluator, args: list[Any]) -> list[Any]:
    return list(args)


@FUNCTIONS.add("createObject", 0, None, blanks="any")
def _create_object(ev: Evaluator, args: list[Any]) -> dict[str, Any]:
    if len(args) % 2:
        raise EvalError("createObject needs a value for every key")
    return {ev.text(k): v for k, v in zip(args[::2], args[1::2], strict=True)}


@FUNCTIONS.add("concat", 0, None, blanks="any")
def _concat(ev: Evaluator, args: list[Any]) -> Any:  # noqa: ANN401
    if any(isinstance(a, list) for a in args):
        unknown = [a for a in args if isinstance(a, Blank)]
        if unknown:
            return ev.unknown("concat", args, unknown)
        out: list[Any] = []
        for arg in args:
            if not isinstance(arg, list):
                reject("concat", arg, "only lists or only text")
            out.extend(arg)
        return out
    return "".join(ev.text(a) for a in args)


@FUNCTIONS.add("length", 1, blanks="any")
def _length(ev: Evaluator, args: list[Any]) -> Any:  # noqa: ANN401
    value = args[0]
    if isinstance(value, str | Blank):
        blanks = [value] if isinstance(value, Blank) else ev.blanks.within(value)
        if any(not b.key.startswith("uniqueString(") for b in blanks):
            return ev.unknown("length", args, blanks)
        known = 0 if isinstance(value, Blank) else len(ev.blanks.show(value))
        return known + sum(UNIQUE_LENGTH - (len(b.text) if known else 0) for b in blanks)
    if isinstance(value, list | dict):
        return len(value)
    reject("length", value, "text, a list or an object")


@FUNCTIONS.add("empty", 1, blanks="any")
def _empty(ev: Evaluator, args: list[Any]) -> Any:  # noqa: ANN401
    value = args[0]
    if value is None:
        return True
    if isinstance(value, Blank):
        if value.identity or value.refs or value.key.startswith("secret:"):
            return False
        return ev.unknown("empty", args, [value])
    if isinstance(value, str) and has_token(value):
        blanks = ev.blanks.within(value)
        if ev.blanks.prefix(value) or ev.blanks.suffix(value) or any(b.identity for b in blanks):
            return False
        return ev.unknown("empty", args, blanks)
    if isinstance(value, str | list | dict):
        return not value
    reject("empty", value, "text, a list or an object")


@FUNCTIONS.add("contains", 2, blanks="any")
def _contains(ev: Evaluator, args: list[Any]) -> Any:  # noqa: ANN401
    box, item = args
    if isinstance(box, Blank):
        return ev.unknown("contains", args, [box])
    if isinstance(box, Mapping):
        if isinstance(item, Blank):
            return ev.unknown("contains", args, [item])
        return get_member(box, ev.text(item)) is not MISSING
    if isinstance(box, str):
        text = ev.text(item)
        if text in box:
            return True
        found = ev.blanks.find([box, item])
        return ev.unknown("contains", args, found) if found else False
    if isinstance(box, list):
        doubts: list[Blank] = []
        for member in box:
            same = ev.call("equals", [member, item])
            if same is True:
                return True
            if isinstance(same, Blank):
                doubts.append(same)
        return ev.unknown("contains", args, doubts) if doubts else False
    reject("contains", box, "text, a list or an object")


@FUNCTIONS.add("first", 1, blanks="inside")
def _first(ev: Evaluator, args: list[Any]) -> Any:  # noqa: ANN401
    value = args[0]
    if isinstance(value, str):
        if has_token(value) and not ev.blanks.prefix(value):
            return ev.unknown("first", args, ev.blanks.within(value))
        return value[:1]
    if not isinstance(value, list):
        reject("first", value, "a list or text")
    return value[0] if value else None


@FUNCTIONS.add("last", 1, blanks="inside")
def _last(ev: Evaluator, args: list[Any]) -> Any:  # noqa: ANN401
    value = args[0]
    if isinstance(value, str):
        if has_token(value) and not ev.blanks.suffix(value):
            return ev.unknown("last", args, ev.blanks.within(value))
        return value[-1:]
    if not isinstance(value, list):
        reject("last", value, "a list or text")
    return value[-1] if value else None


@FUNCTIONS.add("take", 2, blanks="inside", text=True)
def _take(ev: Evaluator, args: list[Any]) -> Any:  # noqa: ANN401
    value, count = args[0], max(number("take", args[1]), 0)
    if isinstance(value, str) and has_token(value):
        if count <= len(ev.blanks.prefix(value)):
            return value[:count]
        return ev.unknown("take", args, ev.blanks.within(value), text=True)
    if not isinstance(value, str | list):
        reject("take", value, "a list or text")
    return value[:count]


@FUNCTIONS.add("skip", 2, blanks="inside", text=True)
def _skip(ev: Evaluator, args: list[Any]) -> Any:  # noqa: ANN401
    value, count = args[0], max(number("skip", args[1]), 0)
    if isinstance(value, str) and has_token(value):
        if count <= len(ev.blanks.prefix(value)):
            return value[count:]
        return ev.unknown("skip", args, ev.blanks.within(value), text=True)
    if not isinstance(value, str | list):
        reject("skip", value, "a list or text")
    return value[count:]


@FUNCTIONS.add("range", 2)
def _range(_ev: Evaluator, args: list[Any]) -> list[int]:
    start, count = number("range", args[0]), number("range", args[1])
    if not 0 <= count <= MAX_RANGE:
        raise EvalError(f"range gives 0 to {MAX_RANGE} numbers, not {count}")
    return list(range(start, start + count))


@FUNCTIONS.add("indexOf", 2)
def _index_of(ev: Evaluator, args: list[Any]) -> int:
    box, item = args
    if isinstance(box, list):
        return next((i for i, v in enumerate(box) if ev.call("equals", [v, item]) is True), -1)
    return string("indexOf", box).lower().find(string("indexOf", item).lower())


@FUNCTIONS.add("lastIndexOf", 2)
def _last_index_of(ev: Evaluator, args: list[Any]) -> int:
    box, item = args
    if isinstance(box, list):
        found = [i for i, v in enumerate(box) if ev.call("equals", [v, item]) is True]
        return found[-1] if found else -1
    return string("lastIndexOf", box).lower().rfind(string("lastIndexOf", item).lower())


@FUNCTIONS.add("union", 1, None, blanks="inside")
def _union(_ev: Evaluator, args: list[Any]) -> Any:  # noqa: ANN401
    if isinstance(args[0], Mapping):
        merged: dict[str, Any] = {}
        for arg in args:
            if arg is None:
                continue
            if not isinstance(arg, Mapping):
                reject("union", arg, "only objects or only lists")
            merged = _merge(merged, arg, 0)
        return merged
    items: list[Any] = []
    for arg in args:
        if not isinstance(arg, list):
            reject("union", arg, "only objects or only lists")
        items.extend(arg)
    return _distinct(items)


def _merge(left: Mapping[str, Any], right: Mapping[str, Any], depth: int) -> dict[str, Any]:
    """Merge objects inside objects; a later value of any other kind replaces the earlier."""
    if depth > MAX_VALUE_DEPTH:
        raise LimitReached("objects are nested too deeply")
    out = dict(left)
    folded = {k.lower(): k for k in out}
    for key, value in right.items():
        name = folded.setdefault(key.lower(), key)
        old = out.get(name)
        if isinstance(old, Mapping) and isinstance(value, Mapping):
            out[name] = _merge(old, value, depth + 1)
        else:
            out[name] = value
    return out


def _distinct(items: list[Any]) -> list[Any]:
    if len(items) > MAX_ITEMS:
        raise LimitReached("an expression builds a list that is too long")
    seen: dict[str, Any] = {}
    for item in items:
        seen.setdefault(key_of(item), item)
    return list(seen.values())


@FUNCTIONS.add("distinct", 1, blanks="inside")
def _distinct_items(_ev: Evaluator, args: list[Any]) -> list[Any]:
    if not isinstance(args[0], list):
        reject("distinct", args[0], "a list")
    return _distinct(args[0])


@FUNCTIONS.add("intersection", 1, None)
def _intersection(_ev: Evaluator, args: list[Any]) -> Any:  # noqa: ANN401
    head, rest = args[0], args[1:]
    if isinstance(head, Mapping):
        return {
            k: v
            for k, v in head.items()
            if all(isinstance(o, Mapping) and get_member(o, k) == v for o in rest)
        }
    if not all(isinstance(a, list) for a in args):
        raise EvalError("intersection needs only objects or only lists")
    others = [{key_of(v) for v in o} for o in rest]
    return _distinct([v for v in head if all(key_of(v) in o for o in others)])


@FUNCTIONS.add("shallowMerge", 1, blanks="inside")
def _shallow_merge(ev: Evaluator, args: list[Any]) -> Any:  # noqa: ANN401
    if not isinstance(args[0], list):
        reject("shallowMerge", args[0], "a list of objects")
    unknown = [v for v in args[0] if isinstance(v, Blank)]
    if unknown:
        return ev.unknown("shallowMerge", args, unknown)
    out: dict[str, Any] = {}
    folded: dict[str, str] = {}
    for item in args[0]:
        if not isinstance(item, Mapping):
            reject("shallowMerge", item, "a list of objects")
        for key, value in item.items():
            out[folded.setdefault(key.lower(), key)] = value
    return out


@FUNCTIONS.add("flatten", 1, blanks="inside")
def _flatten(ev: Evaluator, args: list[Any]) -> Any:  # noqa: ANN401
    if not isinstance(args[0], list):
        reject("flatten", args[0], "a list of lists")
    unknown = [v for v in args[0] if isinstance(v, Blank)]
    if unknown:
        return ev.unknown("flatten", args, unknown)
    out: list[Any] = []
    for item in args[0]:
        if not isinstance(item, list):
            reject("flatten", item, "a list of lists")
        out.extend(item)
        if len(out) > MAX_ITEMS:
            raise LimitReached("an expression builds a list that is too long")
    return out


@FUNCTIONS.add("items", 1, blanks="inside")
def _items(_ev: Evaluator, args: list[Any]) -> list[Any]:
    """``items`` returns the properties sorted by name, as Azure does."""
    if not isinstance(args[0], Mapping):
        reject("items", args[0], "an object")
    return [{"key": k, "value": v} for k, v in sorted(args[0].items(), key=lambda p: p[0].lower())]


@FUNCTIONS.add("objectKeys", 1, blanks="inside")
def _object_keys(_ev: Evaluator, args: list[Any]) -> list[Any]:
    if not isinstance(args[0], Mapping):
        reject("objectKeys", args[0], "an object")
    return sorted(args[0], key=str.lower)


@FUNCTIONS.add("tryGet", 2, None, blanks="inside")
def _try_get(ev: Evaluator, args: list[Any]) -> Any:  # noqa: ANN401
    value = args[0]
    for key in args[1:]:
        if value is None:
            return None
        value = ev.item(value, key)
        if value is MISSING:
            return None
    return value


@FUNCTIONS.add("indexFromEnd", 2, blanks="inside")
def _index_from_end(ev: Evaluator, args: list[Any]) -> Any:  # noqa: ANN401
    value = ev.item(args[0], args[1], from_end=True)
    if value is MISSING:
        raise EvalError("indexFromEnd reads past the start of the list")
    return value


@FUNCTIONS.add("tryIndexFromEnd", 2, blanks="inside")
def _try_index_from_end(ev: Evaluator, args: list[Any]) -> Any:  # noqa: ANN401
    if args[0] is None:
        return None
    value = ev.item(args[0], args[1], from_end=True)
    return None if value is MISSING else value
