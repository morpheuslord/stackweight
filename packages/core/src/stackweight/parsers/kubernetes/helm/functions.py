"""The functions templates call that need nothing but their arguments.

They follow Go's built-in template functions (https://pkg.go.dev/text/template#hdr-Functions),
the Sprig library (https://masterminds.github.io/sprig/) and Helm's own
(https://helm.sh/docs/chart_template_guide/function_list/). What would differ from one run to
the next (random texts, keys, the time) gives a fixed value, so a chart always renders the same.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import math
import posixpath
import re
import zlib
from collections.abc import Callable
from decimal import ROUND_HALF_UP, Context, Decimal
from functools import cmp_to_key
from html import escape
from typing import Any, Final
from urllib.parse import quote_plus, urlsplit

from stackweight.characters import load_json
from stackweight.parsers.kubernetes.documents import read_documents
from stackweight.parsers.kubernetes.helm.errors import TemplateError
from stackweight.parsers.kubernetes.helm.printf import sprintf
from stackweight.parsers.kubernetes.helm.regex import compiled, replacement
from stackweight.parsers.kubernetes.helm.semver import compare_versions, meets, version_parts
from stackweight.parsers.kubernetes.helm.values import (
    MAX_ITEMS,
    MAX_LENGTH,
    Methods,
    is_empty,
    same,
    shown,
    to_json,
    to_yaml,
)

__all__ = ["FUNCTIONS"]

_WORD: Final = re.compile(r"[A-Za-z0-9]+")
_NOW: Final = "2026-01-01T00:00:00Z"
_FIXED: Final = "0123456789abcdefghijklmnopqrstuvwxyz"


def _fail(message: str) -> TemplateError:
    return TemplateError(message)


def _list(value: object, what: str = "a list") -> list[Any]:
    if value is None:
        return []
    if isinstance(value, list):
        return value
    message = f"{what} is needed, not {shown(value)[:60]!r}"
    raise _fail(message)


def _dict(value: object) -> dict[str, Any]:
    if value is None:
        return {}
    if isinstance(value, dict):
        return value
    message = f"a mapping is needed, not {shown(value)[:60]!r}"
    raise _fail(message)


_WHOLE: Final = re.compile(r"[+-]?(?:0[xX][0-9a-fA-F_]+|0[bB][01_]+|0[oO]?[0-7_]+|[1-9][0-9_]*|0)")


def _whole_text(text: str) -> int:
    """Read a text as Go does: ``010`` is octal and anything but a whole number is 0."""
    text = re.sub(r"\.0+$", "", text)
    if len(text) >= 40 or _WHOLE.fullmatch(text) is None:
        return 0
    try:
        return int(re.sub(r"^([+-]?)0(?=[0-7_])", r"\g<1>0o", text), 0)
    except ValueError:  # an underscore out of place
        return 0


def _int(value: object) -> int:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value) if math.isfinite(value) else 0
    return _whole_text(value) if isinstance(value, str) else 0


def _atoi(value: object) -> int:
    text = shown(value)
    return int(text) if re.fullmatch(r"[+-]?[0-9]{1,18}", text) else 0


def _float(value: object) -> float:
    if isinstance(value, int | float):
        return float(value)
    try:
        return float(shown(value))
    except ValueError:
        return 0.0


# Texts


def _json(value: object) -> str:
    """Write JSON as Go does, with the marks of HTML as escapes."""
    return re.sub(r"[<>&]", lambda m: f"\\u{ord(m[0]):04x}", to_json(value))


def _to_text(value: object) -> str:
    """Return a value as Go's ``%v`` writes it; charts compare a missing one with ``<nil>``."""
    return "<nil>" if value is None else shown(value)


def _print(*items: object) -> str:
    """Join values as Go's ``print`` does: with a space between two that are not texts."""
    out = ""
    for index, item in enumerate(items):
        if index and not isinstance(item, str) and not isinstance(items[index - 1], str):
            out += " "
        out += _to_text(item)
    return out


def _html(text: str) -> str:
    return escape(text).replace("&#x27;", "&#39;").replace("&quot;", "&#34;")


def _trunc(size: object, text: object) -> str:
    value, length = shown(text), _int(size)
    return value[:length] if length >= 0 else value[length:]


def _indent(size: object, text: object) -> str:
    pad = " " * max(0, min(_int(size), 200))
    return "\n".join(pad + line for line in shown(text).split("\n"))


def _repeat(count: object, text: object) -> str:
    times, value = max(0, _int(count)), shown(text)
    if times * len(value) > MAX_LENGTH:
        message = "a text grows too long"
        raise _fail(message)
    return value * times


def _substr(start: object, end: object, text: object) -> str:
    value, first, last = shown(text), _int(start), _int(end)
    if first < 0:
        return value[: max(0, last)]
    return value[first:] if last < 0 or last > len(value) else value[first:last]


def _abbrev(width: object, text: object) -> str:
    value, size = shown(text), _int(width)
    return value if size < 4 or len(value) <= size else value[: size - 3] + "..."


def _words(text: object) -> list[str]:
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", shown(text)[:10_000])
    return _WORD.findall(spaced)


def _camel(text: object) -> str:
    value = shown(text)
    return "".join(p[:1].upper() + p[1:] for p in re.split(r"[_\- ]+", value))


def _title(text: object) -> str:
    """Raise the first letter after anything that is not a letter, digit or underscore."""
    return re.sub(r"(?<!\w)\w", lambda m: m[0].upper(), shown(text))


def _quoted(*items: object) -> str:
    return " ".join(json.dumps(shown(i), ensure_ascii=False) for i in items if i is not None)


def _single(*items: object) -> str:
    return " ".join(f"'{shown(i)}'" for i in items if i is not None)


def _join(separator: object, items: object) -> str:
    listed = items if isinstance(items, list) else [] if items is None else [items]
    return shown(separator).join(shown(i) for i in listed if i is not None)


def _split(separator: object, text: object) -> dict[str, str]:
    parts = _split_list(separator, text)
    return {f"_{i}": part for i, part in enumerate(parts)}


def _split_list(separator: object, text: object) -> list[Any]:
    mark, value = shown(separator), shown(text)
    return value.split(mark) if mark else list(value)


def _splitn(separator: object, count: object, text: object) -> dict[str, str]:
    parts = shown(text).split(shown(separator), max(0, _int(count) - 1))
    return {f"_{i}": part for i, part in enumerate(parts)}


def _b64dec(text: object) -> str:
    try:
        return base64.b64decode(shown(text), validate=True).decode("utf-8", "replace")
    except (binascii.Error, ValueError) as exc:
        return str(exc)


def _hash(name: str) -> Callable[[object], str]:
    def digest(text: object) -> str:
        made = hashlib.new(name, shown(text).encode(), usedforsecurity=False)
        return made.hexdigest()

    return digest


def _random(count: object) -> str:
    size = max(0, min(_int(count), 10_000))
    return (_FIXED * (size // len(_FIXED) + 1))[:size]


def _certificate(*_: object) -> dict[str, str]:
    return {"Cert": "certificate", "Key": "key"}


# Expressions


def _matches(pattern: object, text: object) -> bool:
    return compiled(pattern, shown(text)).search(shown(text)) is not None


def _find(pattern: object, text: object) -> str:
    match = compiled(pattern, shown(text)).search(shown(text))
    return str(match[0]) if match is not None else ""


def _find_all(pattern: object, text: object, count: object) -> list[Any]:
    found = [m[0] for m in compiled(pattern, shown(text)).finditer(shown(text))]
    return found if _int(count) < 0 else found[: _int(count)]


def _replace_all(pattern: object, text: object, new: object) -> str:
    return str(compiled(pattern, shown(text)).sub(replacement(shown(new)), shown(text)))


def _replace_literal(pattern: object, text: object, new: object) -> str:
    return str(compiled(pattern, shown(text)).sub(lambda _: shown(new), shown(text)))


def _regex_split(pattern: object, text: object, count: object) -> list[Any]:
    limit = _int(count)
    expression = compiled(pattern, shown(text))
    out: list[Any] = []
    position = 0
    for match in expression.finditer(shown(text)):
        if limit > 0 and len(out) >= limit - 1:
            break
        out.append(shown(text)[position : match.start()])
        position = match.end()
    return [*out, shown(text)[position:]]


# Numbers


_EXACT: Final = Context(prec=800, rounding=ROUND_HALF_UP)
_PLACES: Final = Decimal(1).scaleb(-16)


def _decimal(value: object) -> Decimal:
    number = _float(value)
    if not math.isfinite(number):
        message = f"{shown(value)[:40]!r} is not a number to calculate with"
        raise _fail(message)
    return Decimal(repr(number))


def _exactly(step: Callable[[Decimal, Decimal], Decimal], *numbers: object) -> float:
    """Calculate with decimals from left to right, as Sprig does: 0.29 times 100 is 29."""
    first, *rest = map(_decimal, numbers)
    for number in rest:
        first = step(first, number)
    return float(first)


def _quotient(left: Decimal, right: Decimal) -> Decimal:
    if not right:
        message = "a number is divided by zero"
        raise _fail(message)
    return _EXACT.quantize(_EXACT.divide(left, right), _PLACES)  # what Sprig's library keeps


def _round(value: object, places: object, half: object = 0.5) -> float:
    factor = 10.0 ** max(-15, min(_int(places), 15))
    scaled = _float(value) * factor
    whole = math.floor(scaled)
    # Sprig looks at the part behind the point with its sign, so it rounds -1.5 to -2.
    return (whole + (1 if math.modf(scaled)[0] >= _float(half) else 0)) / factor


def _until(count: object) -> list[Any]:
    size = _int(count)
    if abs(size) > MAX_ITEMS:
        message = "a list grows too long"
        raise _fail(message)
    return list(range(size)) if size >= 0 else list(range(0, size, -1))


def _until_step(start: object, stop: object, step: object) -> list[Any]:
    first, last, by = _int(start), _int(stop), _int(step)
    if by == 0 or (last > first) != (by > 0):
        return []
    if abs((last - first) // by) > MAX_ITEMS:
        message = "a list grows too long"
        raise _fail(message)
    return list(range(first, last, by))


def _seq(*numbers: object) -> str:
    given = [_int(n) for n in numbers]
    if not given or len(given) > 3:
        return ""
    first = given[0] if len(given) > 1 else 1
    last = given[-1]
    by = given[1] if len(given) == 3 else (1 if last >= first else -1)
    if by == 0 or abs((last - first) // by) > MAX_ITEMS:
        return ""
    return " ".join(str(n) for n in range(first, last + (1 if by > 0 else -1), by))


def _divide(left: object, right: object) -> int:
    a, b = _int(left), _int(right)
    if b == 0:
        message = "a number is divided by zero"
        raise _fail(message)
    return abs(a) // abs(b) * (1 if (a < 0) == (b < 0) else -1)


def _modulo(left: object, right: object) -> int:
    return _int(left) - _divide(left, right) * _int(right)


def _multiply(*numbers: object) -> int:
    out = 1
    for number in numbers:
        out *= _int(number)
        if abs(out) >= 2**63:
            message = "a number grows too large"
            raise _fail(message)
    return out


# Comparisons


def _order(left: object, right: object) -> int:
    if isinstance(left, str) and isinstance(right, str):
        return (left > right) - (left < right)
    if isinstance(left, int | float) and isinstance(right, int | float):
        return (left > right) - (left < right)
    message = f"{shown(left)[:40]!r} and {shown(right)[:40]!r} cannot be compared"
    raise _fail(message)


def _equal(first: object, *others: object) -> bool:
    return any(same(first, other) for other in others)


# Lists and mappings


def _length(value: object) -> int:
    if isinstance(value, str):
        return len(value.encode())
    if isinstance(value, list | dict):
        return len(value)
    if value is None:
        return 0
    message = "len of something that has no length"
    raise _fail(message)


def _index(value: object, *keys: object) -> object:
    for key in keys:
        if isinstance(value, dict):
            value = value.get(shown(key))
        elif isinstance(value, list | str):
            place = _int(key)
            if not 0 <= place < len(value):
                message = f"index {place} is outside the list"
                raise _fail(message)
            value = value[place] if isinstance(value, list) else ord(value[place])
        elif value is None:
            return None
        else:
            message = f"{shown(value)[:40]!r} has no items"
            raise _fail(message)
    return value


def _slice(value: object, *places: object) -> object:
    given = [_int(p) for p in places]
    first, last = given[0] if given else 0, given[1] if len(given) > 1 else None
    if isinstance(value, str | list) and first >= 0 and (last is None or last >= 0):
        return value[first:last]
    message = "a slice does not fit its list"
    raise _fail(message)


def _pairs(*items: object) -> dict[str, Any]:
    return {
        shown(items[i]): items[i + 1] if i + 1 < len(items) else "" for i in range(0, len(items), 2)
    }


def _set(target: object, key: object, value: object) -> dict[str, Any]:
    found = _dict(target)
    found[shown(key)] = value
    return found


def _unset(target: object, key: object) -> dict[str, Any]:
    found = _dict(target)
    found.pop(shown(key), None)
    return found


def _dig(*items: object) -> object:
    if len(items) < 3:
        message = "dig needs a key, a default and a mapping"
        raise _fail(message)
    *keys, default, found = items
    for key in keys:
        if not isinstance(found, dict) or shown(key) not in found:
            return default
        found = found[shown(key)]
    return found


def _merge_into(target: dict[str, Any], other: dict[str, Any], *, over: bool, depth: int) -> None:
    """Add ``other`` to ``target`` as Sprig's ``merge`` and ``mergeOverwrite`` do.

    Without ``over`` only what ``target`` lacks or has empty is filled in. With it every key of
    ``other`` counts, also ``false``, 0 and an empty text
    (https://masterminds.github.io/sprig/dicts.html).
    """
    if depth > 80:
        message = "a value is too large"
        raise _fail(message)
    for key, value in other.items():
        old = target.get(key)
        if isinstance(old, dict) and isinstance(value, dict) and old is not value:
            _merge_into(old, value, over=over, depth=depth + 1)
        elif over or (value is not None and is_empty(old)):
            target[key] = value


def _merge(*maps: object) -> dict[str, Any]:
    target = _dict(maps[0]) if maps else {}
    for other in maps[1:]:
        _merge_into(target, _dict(other), over=False, depth=0)
    return target


def _merge_over(*maps: object) -> dict[str, Any]:
    target = _dict(maps[0]) if maps else {}
    for other in maps[1:]:
        _merge_into(target, _dict(other), over=True, depth=0)
    return target


def _copy(value: object) -> object:
    left = [MAX_ITEMS]

    def walk(item: object, depth: int) -> object:
        left[0] -= 1
        if left[0] < 0 or depth > 80:
            message = "a value is too large"
            raise _fail(message)
        if isinstance(item, dict):
            return {k: walk(v, depth + 1) for k, v in item.items()}
        return [walk(v, depth + 1) for v in item] if isinstance(item, list) else item

    return walk(value, 0)


def _keys(*maps: object) -> list[Any]:
    return [key for found in maps for key in sorted(_dict(found))]


def _sorted_text(items: object) -> list[Any]:
    return sorted(shown(i) for i in _list(items) if i is not None)


def _unique(items: object) -> list[Any]:
    out: list[Any] = []
    seen: set[str] = set()
    for item in _list(items):
        key = f"{type(item).__name__}:{to_json(item)}"
        if key not in seen:
            seen.add(key)
            out.append(item)
    return out


def _has(needle: object, items: object) -> bool:
    return any(same(needle, item) for item in _list(items))


def _concat(*lists: object) -> list[Any]:
    return [item for found in lists for item in _list(found)]


def _chunk(size: object, items: object) -> list[Any]:
    step, found = max(1, _int(size)), _list(items)
    return [found[i : i + step] for i in range(0, len(found), step)]


# Paths, as Go reads them


def _clean(path: object) -> str:
    return re.sub(r"^//", "/", posixpath.normpath(shown(path) or "."))


def _base(path: object) -> str:
    text = shown(path)
    return posixpath.basename(text.rstrip("/")) or ("/" if text else ".")


def _dir(path: object) -> str:
    return _clean(posixpath.dirname(shown(path)))


def _extension(path: object) -> str:
    _, dot, after = shown(path).rpartition("/")[2].rpartition(".")
    return dot + after if dot else ""


# Kinds


def _kind(value: object) -> str:
    if value is None:
        return "invalid"
    names = {bool: "bool", str: "string", dict: "map", list: "slice", int: "int", float: "float64"}
    return names.get(type(value), "struct")


def _kind_is(kind: object, value: object) -> bool:
    found, wanted = _kind(value), shown(kind)
    # Numbers of a values file are float64 to a chart, and whole ones often tested as int.
    whole = found in ("int", "float64") and wanted in ("int", "int64", "float64")
    return found == wanted or (whole and (found == "int" or wanted == "float64"))


def _type(value: object) -> str:
    names = {"map": "map[string]interface {}", "slice": "[]interface {}", "invalid": "<nil>"}
    return names.get(_kind(value), _kind(value))


def _type_is(name: object, value: object) -> bool:
    wanted = shown(name).lstrip("*")
    return _type(value) == wanted or _kind_is(wanted, value)


# Formats


def _from_yaml(text: object) -> dict[str, Any]:
    documents = read_documents(shown(text))
    if not documents:
        return {}
    if documents[0].problem is not None:
        return {"Error": documents[0].problem}
    data = documents[0].data
    return data if isinstance(data, dict) else {"Error": "not a mapping"} if data else {}


def _from_yaml_array(text: object) -> list[Any]:
    documents = read_documents(shown(text))
    data = documents[0].data if documents else []
    return data if isinstance(data, list) else []


def _from_json(text: object) -> Any:  # noqa: ANN401
    try:
        return load_json(shown(text))
    except (ValueError, RecursionError) as exc:
        return {"Error": str(exc)}


def _toml_key(key: str) -> str:
    return key if re.fullmatch(r"[A-Za-z0-9_-]+", key) else json.dumps(key)


def _toml(value: object, path: tuple[str, ...] = ()) -> str:
    found, lines = _dict(value), []
    if len(path) > 40:
        message = "a value is too large"
        raise _fail(message)
    for key, item in sorted(found.items()):
        if not isinstance(item, dict) and item is not None:
            lines.append(f"{_toml_key(key)} = {to_json(item)}")
    for key, item in sorted(found.items()):
        if isinstance(item, dict):
            inner = (*path, key)
            head = ".".join(_toml_key(k) for k in inner)
            lines.append(f"[{head}]\n{_toml(item, inner)}".rstrip("\n"))
    return "\n".join(lines) + "\n"


def _url_parse(text: object) -> dict[str, Any]:
    try:
        parts = urlsplit(shown(text))
    except ValueError:
        message = f"{shown(text)[:80]!r} is not a web address"
        raise _fail(message) from None
    user, _, host = parts.netloc.rpartition("@")
    return {
        "scheme": parts.scheme,
        "host": host,
        "hostname": parts.hostname or "",
        "path": parts.path,
        "query": parts.query,
        "fragment": parts.fragment,
        "opaque": "",
        "userinfo": user,
    }


def _url_join(value: object) -> str:
    parts = {k: shown(v) for k, v in _dict(value).items()}
    text = f"{parts['scheme']}://" if parts.get("scheme") else ""
    text += f"{parts['userinfo']}@" if parts.get("userinfo") else ""
    text += parts.get("host", "") + parts.get("path", "")
    text += f"?{parts['query']}" if parts.get("query") else ""
    return text + (f"#{parts['fragment']}" if parts.get("fragment") else "")


def _semver(text: object) -> Methods:
    version = shown(text)
    major, minor, patch, before, built = version_parts(version)
    fields = {"Major": major, "Minor": minor, "Patch": patch, "Prerelease": before}
    return Methods(
        {
            "Compare": lambda other: compare_versions(version, shown(other)),
            "Equal": lambda other: compare_versions(version, shown(other)) == 0,
            "GreaterThan": lambda other: compare_versions(version, shown(other)) > 0,
            "LessThan": lambda other: compare_versions(version, shown(other)) < 0,
            "Original": lambda: version,
        },
        fields | {"Metadata": built},
        text=version.removeprefix("v"),
    )


def _sort_versions(items: object) -> list[Any]:
    return sorted(_list(items), key=cmp_to_key(lambda a, b: compare_versions(shown(a), shown(b))))


def _coalesce(*items: object) -> object:
    return next((i for i in items if not is_empty(i)), None)


def _default(other: object, value: object = None) -> object:
    return other if is_empty(value) else value


def _required(message: object, value: object) -> object:
    if value is None or value == "":
        raise _fail(shown(message))
    return value


def _failed(message: object) -> object:
    raise _fail(shown(message))


def _call(function: object, *_: object) -> object:
    message = f"{shown(function)[:40]!r} is not a function"
    raise _fail(message)


FUNCTIONS: Final[dict[str, Callable[..., object]]] = {
    # Go
    "call": _call,
    "eq": _equal,
    "ge": lambda a, b: _order(a, b) >= 0,
    "gt": lambda a, b: _order(a, b) > 0,
    "html": lambda *a: _html(_print(*a)),
    "index": _index,
    "js": lambda *a: json.dumps("".join(map(shown, a)))[1:-1],
    "le": lambda a, b: _order(a, b) <= 0,
    "len": _length,
    "lt": lambda a, b: _order(a, b) < 0,
    "ne": lambda a, b: not same(a, b),
    "not": is_empty,
    "print": _print,
    "printf": lambda f, *a: sprintf(shown(f), a),
    "println": lambda *a: " ".join(map(_to_text, a)) + "\n",
    "slice": _slice,
    "urlquery": lambda *a: quote_plus(_print(*a), safe=""),
    # Texts
    "abbrev": _abbrev,
    "abbrevboth": lambda _, width, text: _abbrev(width, text),
    "camelcase": _camel,
    "cat": lambda *a: " ".join(shown(i) for i in a if i is not None),
    "contains": lambda part, text: shown(part) in shown(text),
    "hasPrefix": lambda part, text: shown(text).startswith(shown(part)),
    "hasSuffix": lambda part, text: shown(text).endswith(shown(part)),
    "indent": _indent,
    "initials": lambda text: "".join(w[0] for w in shown(text).split()),
    "join": _join,
    "kebabcase": lambda text: "-".join(_words(text)).lower(),
    "lower": lambda text: shown(text).lower(),
    "nindent": lambda size, text: "\n" + _indent(size, text),
    "nospace": lambda text: "".join(shown(text).split()),
    "plural": lambda one, many, count: one if _int(count) == 1 else many,
    "quote": _quoted,
    "repeat": _repeat,
    "replace": lambda old, new, text: shown(text).replace(shown(old), shown(new)),
    "shuffle": shown,
    "snakecase": lambda text: "_".join(_words(text)).lower(),
    "sortAlpha": _sorted_text,
    "split": _split,
    "splitList": _split_list,
    "splitn": _splitn,
    "squote": _single,
    "substr": _substr,
    "swapcase": lambda text: shown(text).swapcase(),
    "title": _title,
    "toString": _to_text,
    "toStrings": lambda items: [shown(i) for i in _list(items) if i is not None],
    "trim": lambda text: shown(text).strip(),
    "trimAll": lambda marks, text: shown(text).strip(shown(marks)),
    "trimPrefix": lambda part, text: shown(text).removeprefix(shown(part)),
    "trimSuffix": lambda part, text: shown(text).removesuffix(shown(part)),
    "trimall": lambda marks, text: shown(text).strip(shown(marks)),
    "trunc": _trunc,
    "untitle": lambda text: re.sub(r"(?<!\S)\S", lambda m: m[0].lower(), shown(text)),
    "upper": lambda text: shown(text).upper(),
    "wrap": lambda _, text: shown(text),
    "wrapWith": lambda _, __, text: shown(text),
    # Expressions
    "regexFind": _find,
    "regexFindAll": _find_all,
    "regexMatch": _matches,
    "regexQuoteMeta": lambda text: re.escape(shown(text)),
    "regexReplaceAll": _replace_all,
    "regexReplaceAllLiteral": _replace_literal,
    "regexSplit": _regex_split,
    # Numbers
    "add": lambda *a: sum(map(_int, a)),
    "add1": lambda a: _int(a) + 1,
    "add1f": lambda a: _exactly(_EXACT.add, a, 1),
    "addf": lambda *a: _exactly(_EXACT.add, 0, *a),
    "atoi": _atoi,
    "biggest": lambda *a: max(map(_int, a)),
    "ceil": lambda a: float(math.ceil(_float(a))),
    "div": _divide,
    "divf": lambda a, *b: _exactly(_quotient, a, *b),
    "float64": _float,
    "floor": lambda a: float(math.floor(_float(a))),
    "int": _int,
    "int64": _int,
    "max": lambda *a: max(map(_int, a)),
    "maxf": lambda *a: max(map(_float, a)),
    "min": lambda *a: min(map(_int, a)),
    "minf": lambda *a: min(map(_float, a)),
    "mod": _modulo,
    "mul": _multiply,
    "mulf": lambda a, *b: _exactly(_EXACT.multiply, a, *b),
    "round": _round,
    "seq": _seq,
    "sub": lambda a, b: _int(a) - _int(b),
    "subf": lambda a, *b: _exactly(_EXACT.subtract, a, *b),
    "toDecimal": lambda text: int(shown(text), 8) if shown(text).isdigit() else 0,
    "until": _until,
    "untilStep": _until_step,
    # Lists and mappings
    "append": lambda items, item: [*_list(items), item],
    "chunk": _chunk,
    "compact": lambda items: [i for i in _list(items) if not is_empty(i)],
    "concat": _concat,
    "deepCopy": _copy,
    "deepEqual": same,
    "dict": _pairs,
    "dig": _dig,
    "first": lambda items: (_list(items) or [None])[0],
    "get": lambda found, key: _dict(found).get(shown(key), ""),
    "has": _has,
    "hasKey": lambda found, key: shown(key) in _dict(found),
    "initial": lambda items: _list(items)[:-1],
    "keys": _keys,
    "last": lambda items: (_list(items) or [None])[-1],
    "list": lambda *a: list(a),
    "merge": _merge,
    "mergeOverwrite": _merge_over,
    "omit": lambda found, *keys: {
        k: v for k, v in _dict(found).items() if k not in set(map(shown, keys))
    },
    "pick": lambda found, *keys: {
        k: v for k, v in _dict(found).items() if k in set(map(shown, keys))
    },
    "pluck": lambda key, *maps: [_dict(m)[shown(key)] for m in maps if shown(key) in _dict(m)],
    "prepend": lambda items, item: [item, *_list(items)],
    "push": lambda items, item: [*_list(items), item],
    "rest": lambda items: _list(items)[1:],
    "reverse": lambda items: _list(items)[::-1],
    "set": _set,
    "tuple": lambda *a: list(a),
    "uniq": _unique,
    "unset": _unset,
    "values": lambda *maps: [v for m in maps for _, v in sorted(_dict(m).items())],
    "without": lambda items, *gone: [i for i in _list(items) if not _has(i, list(gone))],
    # Logic and kinds
    "all": lambda *a: all(not is_empty(i) for i in a),
    "any": lambda *a: any(not is_empty(i) for i in a),
    "coalesce": _coalesce,
    "default": _default,
    "empty": is_empty,
    "fail": _failed,
    "kindIs": _kind_is,
    "kindOf": _kind,
    "required": _required,
    "ternary": lambda yes, no, test: yes if test is True or not is_empty(test) else no,
    "typeIs": _type_is,
    "typeIsLike": _type_is,
    "typeOf": _type,
    # Formats
    "b32dec": shown,
    "b32enc": lambda text: base64.b32encode(shown(text).encode()).decode(),
    "b64dec": _b64dec,
    "b64enc": lambda text: base64.b64encode(shown(text).encode()).decode(),
    "fromJson": _from_json,
    "fromJsonArray": _from_json,
    "fromYaml": _from_yaml,
    "fromYamlArray": _from_yaml_array,
    "toJson": _json,
    "toPrettyJson": lambda value: to_json(value, indent=2),
    "toRawJson": to_json,
    "toToml": _toml,
    "toYaml": to_yaml,
    "toYamlPretty": to_yaml,
    # Versions, paths and addresses
    "base": _base,
    "clean": _clean,
    "dir": _dir,
    "ext": _extension,
    "getHostByName": lambda _: "",
    "isAbs": lambda path: shown(path).startswith("/"),
    "osBase": _base,
    "osClean": _clean,
    "osDir": _dir,
    "osExt": _extension,
    "osIsAbs": lambda path: shown(path).startswith("/"),
    "semver": _semver,
    "semverCompare": lambda wanted, version: meets(shown(wanted), shown(version)),
    "sortVersions": _sort_versions,
    "urlJoin": _url_join,
    "urlParse": _url_parse,
    # Checksums, and secrets that a real install would make up
    "adler32sum": lambda text: str(zlib.adler32(shown(text).encode())),
    "bcrypt": lambda _: "hashed",
    "buildCustomCert": _certificate,
    "decryptAES": lambda *_: "",
    "derivePassword": lambda *_: _random(16),
    "encryptAES": lambda *_: "encrypted",
    "genCA": _certificate,
    "genCAWithKey": _certificate,
    "genPrivateKey": lambda *_: "key",
    "genSelfSignedCert": _certificate,
    "genSelfSignedCertWithKey": _certificate,
    "genSignedCert": _certificate,
    "genSignedCertWithKey": _certificate,
    "htpasswd": lambda user, _: f"{shown(user)}:hashed",
    "randAlpha": _random,
    "randAlphaNum": _random,
    "randAscii": _random,
    "randBytes": lambda count: base64.b64encode(_random(count).encode()).decode(),
    "randInt": lambda low, _: _int(low),
    "randNumeric": lambda count: "1" * max(0, min(_int(count), 10_000)),
    "sha1sum": _hash("sha1"),
    "sha256sum": _hash("sha256"),
    "sha512sum": _hash("sha512"),
    "uuidv4": lambda: "00000000-0000-4000-8000-000000000000",
    # Time
    "ago": lambda _: "0s",
    "date": lambda *_: "2026-01-01",
    "dateInZone": lambda *_: "2026-01-01",
    "dateModify": lambda _, when: when,
    "date_in_zone": lambda *_: "2026-01-01",
    "date_modify": lambda _, when: when,
    "duration": shown,
    "durationRound": shown,
    "htmlDate": lambda _: "2026-01-01",
    "htmlDateInZone": lambda *_: "2026-01-01",
    "now": lambda: Methods(
        {
            "Format": lambda *_: _NOW,
            "String": lambda: _NOW,
            "Unix": lambda: 1_767_225_600,
            "UTC": lambda: _NOW,
            "Year": lambda: 2026,
        },
        text=_NOW,
    ),
    "toDate": lambda _, text: text,
    "unixEpoch": lambda _: "1767225600",
}
"""Functions by name. A name that starts with ``must`` is the same function."""
