r"""String functions.

Lengths and offsets count grapheme clusters, as Terraform does, using the ``regex`` module's
``\X`` pattern. Regular expressions also use ``regex``, which accepts the RE2 syntax that
Terraform configurations use in practice (including ``(?P<name>...)`` groups). Terraform's RE2
runs in linear time and Python's engines backtrack, so every match runs with a time limit
(``REGEX_TIMEOUT_SECONDS``) and a pattern that hits it becomes an error, not a hang.
"""

from __future__ import annotations

import posixpath
import re

import regex

from stackweight.parsers.terraform.fnbase import HclFunction, arity, fn
from stackweight.parsers.terraform.hclvalues import (
    EvalError,
    HclValue,
    checked_text,
    to_number,
    to_string,
    type_name,
)

REGEX_TIMEOUT_SECONDS = 1.0
MAX_INDENT = 4096


def graphemes(text: str) -> list[str]:
    """Split ``text`` into user-perceived characters (extended grapheme clusters)."""
    return list(regex.findall(r"\X", text))


def _text(name: str, value: HclValue) -> str:
    if value is None:
        raise EvalError(f"{name}: argument must not be null")
    return to_string(value)


def _int(name: str, value: HclValue) -> int:
    number = to_number(value)
    if not isinstance(number, int):
        raise EvalError(f"{name}: {number} is not a whole number")
    return number


@fn("chomp")
def _chomp(*args: HclValue) -> HclValue:
    arity("chomp", args, 1)
    # Strip trailing newlines without a regex: a pattern like (\r\n|\r|\n)+\Z backtracks
    # polynomially on long runs of newlines that are not at the end of the string.
    return _text("chomp", args[0]).rstrip("\r\n")


@fn("indent")
def _indent(*args: HclValue) -> HclValue:
    arity("indent", args, 2)
    width = _int("indent", args[0])
    if not 0 <= width <= MAX_INDENT:
        raise EvalError(f"indent: width must be between 0 and {MAX_INDENT}")
    pad = " " * width
    text = _text("indent", args[1])
    checked_text(len(text) + text.count("\n") * width)
    return text.replace("\n", "\n" + pad)


@fn("join")
def _join(*args: HclValue) -> HclValue:
    if len(args) < 2:
        raise EvalError("join: needs a separator and at least one list")
    separator = _text("join", args[0])
    items: list[str] = []
    for value in args[1:]:
        if not isinstance(value, list):
            raise EvalError(f"join: expected a list, got {type_name(value)}")
        items.extend(_text("join", item) for item in value)
    checked_text(sum(map(len, items)) + len(separator) * len(items))
    return separator.join(items)


@fn("lower")
def _lower(*args: HclValue) -> HclValue:
    arity("lower", args, 1)
    return _text("lower", args[0]).lower()


@fn("upper")
def _upper(*args: HclValue) -> HclValue:
    arity("upper", args, 1)
    return _text("upper", args[0]).upper()


def _compile(name: str, pattern: HclValue) -> regex.Pattern[str]:
    try:
        return regex.compile(_text(name, pattern))
    except regex.error as exc:
        raise EvalError(f"{name}: invalid regular expression: {exc}") from exc


def _match_value(compiled: regex.Pattern[str], match: regex.Match[str]) -> HclValue:
    if compiled.groupindex:
        return {k: match.group(k) for k in compiled.groupindex}
    if compiled.groups:
        return list(match.groups())
    return match.group(0)


@fn("regex")
def _regex(*args: HclValue) -> HclValue:
    arity("regex", args, 2)
    compiled = _compile("regex", args[0])
    try:
        match = compiled.search(_text("regex", args[1]), timeout=REGEX_TIMEOUT_SECONDS)
    except TimeoutError as exc:
        raise EvalError("regex: pattern took too long to match") from exc
    if match is None:
        raise EvalError("regex: pattern did not match")
    return _match_value(compiled, match)


@fn("regexall")
def _regexall(*args: HclValue) -> HclValue:
    arity("regexall", args, 2)
    compiled = _compile("regexall", args[0])
    text = _text("regexall", args[1])
    try:
        matches = list(compiled.finditer(text, timeout=REGEX_TIMEOUT_SECONDS))
    except TimeoutError as exc:
        raise EvalError("regexall: pattern took too long to match") from exc
    return [_match_value(compiled, m) for m in matches]


_GO_GROUP = re.compile(r"\$(\$|\{(\w+)\}|(\w+))")


def _go_replacement(template: str, compiled: regex.Pattern[str]) -> str:
    r"""Translate Go's ``$1`` / ``${name}`` replacement syntax to Python's ``\g<...>``.

    As in Go, ``$name`` takes the longest run of letters, digits and underscores, and a group
    that does not exist expands to nothing.
    """
    out: list[str] = []
    position = 0
    for match in _GO_GROUP.finditer(template):
        out.append(template[position : match.start()].replace("\\", "\\\\"))
        group = match.group(2) or match.group(3)
        if match.group(1) == "$":
            out.append("$")
        elif group in compiled.groupindex or (group.isdigit() and int(group) <= compiled.groups):
            out.append(f"\\g<{group}>")
        position = match.end()
    out.append(template[position:].replace("\\", "\\\\"))
    return "".join(out)


@fn("basename")
def _basename(*args: HclValue) -> HclValue:
    """The last part of a path; the file does not have to exist."""
    arity("basename", args, 1)
    path = _text("basename", args[0])
    return path.rstrip("/").rsplit("/", 1)[-1] or ("/" if path else ".")


@fn("dirname")
def _dirname(*args: HclValue) -> HclValue:
    """Everything before the last part of a path."""
    arity("dirname", args, 1)
    path = _text("dirname", args[0])
    head, slash, _ = path.rpartition("/")
    return posixpath.normpath(head) if head else ("/" if slash else ".")


@fn("replace")
def _replace(*args: HclValue) -> HclValue:
    arity("replace", args, 3)
    text, search, replacement = (_text("replace", a) for a in args)
    if len(search) > 1 and search.startswith("/") and search.endswith("/"):
        compiled = _compile("replace", search[1:-1])
        template = _go_replacement(replacement, compiled)
        checked_text((len(text) + 1) * (len(replacement) + 1) if len(replacement) > 1000 else 0)
        try:
            return compiled.sub(template, text, timeout=REGEX_TIMEOUT_SECONDS)
        except TimeoutError as exc:
            raise EvalError("replace: pattern took too long to match") from exc
    checked_text(len(text) + (text.count(search) if search else len(text) + 1) * len(replacement))
    return text.replace(search, replacement)


@fn("split")
def _split(*args: HclValue) -> HclValue:
    arity("split", args, 2)
    separator, text = _text("split", args[0]), _text("split", args[1])
    return list(text) if separator == "" else list(text.split(separator))


@fn("strrev")
def _strrev(*args: HclValue) -> HclValue:
    arity("strrev", args, 1)
    return "".join(reversed(graphemes(_text("strrev", args[0]))))


@fn("substr")
def _substr(*args: HclValue) -> HclValue:
    arity("substr", args, 3)
    chars = graphemes(_text("substr", args[0]))
    offset, length = _int("substr", args[1]), _int("substr", args[2])
    if offset < 0:
        offset += len(chars)
    if not 0 <= offset <= len(chars):
        raise EvalError("substr: offset out of range")
    if length < -1:
        raise EvalError("substr: length must be -1 or more")
    end = len(chars) if length == -1 else min(offset + length, len(chars))
    return "".join(chars[offset:end])


def _is_separator(char: str) -> bool:
    """Go's ``strings.Title`` rule: letters, digits and underscore are part of a word."""
    if char.isascii():
        return not (char.isalnum() or char == "_")
    if char.isalpha() or char.isdigit():
        return False
    return char.isspace()


@fn("title")
def _title(*args: HclValue) -> HclValue:
    arity("title", args, 1)
    out: list[str] = []
    previous = " "
    for char in _text("title", args[0]):
        out.append(char.upper() if _is_separator(previous) else char)
        previous = char
    return "".join(out)


@fn("trim")
def _trim(*args: HclValue) -> HclValue:
    arity("trim", args, 2)
    return _text("trim", args[0]).strip(_text("trim", args[1]))


@fn("startswith")
def _startswith(*args: HclValue) -> HclValue:
    arity("startswith", args, 2)
    return _text("startswith", args[0]).startswith(_text("startswith", args[1]))


@fn("endswith")
def _endswith(*args: HclValue) -> HclValue:
    arity("endswith", args, 2)
    return _text("endswith", args[0]).endswith(_text("endswith", args[1]))


@fn("strcontains")
def _strcontains(*args: HclValue) -> HclValue:
    arity("strcontains", args, 2)
    return _text("strcontains", args[1]) in _text("strcontains", args[0])


@fn("trimprefix")
def _trimprefix(*args: HclValue) -> HclValue:
    arity("trimprefix", args, 2)
    return _text("trimprefix", args[0]).removeprefix(_text("trimprefix", args[1]))


@fn("trimsuffix")
def _trimsuffix(*args: HclValue) -> HclValue:
    arity("trimsuffix", args, 2)
    return _text("trimsuffix", args[0]).removesuffix(_text("trimsuffix", args[1]))


@fn("trimspace")
def _trimspace(*args: HclValue) -> HclValue:
    arity("trimspace", args, 1)
    return _text("trimspace", args[0]).strip()


FUNCTIONS: list[HclFunction] = [
    _chomp,
    _indent,
    _join,
    _lower,
    _upper,
    _regex,
    _regexall,
    _replace,
    _split,
    _strrev,
    _substr,
    _title,
    _trim,
    _startswith,
    _endswith,
    _strcontains,
    _trimprefix,
    _trimsuffix,
    _trimspace,
    _basename,
    _dirname,
]
