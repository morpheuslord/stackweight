"""Evaluate CloudFormation's intrinsic functions on plain data.

An input that is not known gives an unknown with the reason instead of a failure, and a
function used wrongly gives an unknown that says so, so one bad property never costs the
rest of the template. The functions follow
https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/intrinsic-function-reference.html
and, for ``Fn::Length``, ``Fn::ToJsonString``, ``Fn::ForEach`` and ``DefaultValue``,
https://docs.aws.amazon.com/AWSCloudFormation/latest/TemplateReference/transform-aws-languageextensions.html.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Callable, Mapping
from typing import Any, Final, Protocol

from stackweight.models.values import Unknown
from stackweight.parsers.cloudformation.loader import MAX_DEPTH
from stackweight.parsers.cloudformation.values import (
    NO_VALUE,
    Hidden,
    deployed,
    document_text,
    find_unknown,
    hidden_as,
    joined,
    pieces,
    plain,
    text_of,
    unknown,
)
from stackweight.parsers.mapped.build import Assumed

__all__ = ["MAX_LOOP_ITEMS", "Evaluator", "Names"]

MAX_LOOP_ITEMS: Final = 20_000
"""Most entries ``Fn::ForEach`` may make in one template."""

_MAX_CIDRS: Final = 256
_MAX_SKIPPED: Final = 20
_MAX_SCAN: Final = 500
_PLACEHOLDER: Final = re.compile(r"\$\{([^{}]*)\}")
_DYNAMIC: Final = re.compile(r"\{\{resolve:([a-z-]+):([^{}]*)\}\}")
_DYNAMIC_FROM: Final = {
    "ssm": "Parameter Store",
    "ssm-secure": "Parameter Store",
    "secretsmanager": "Secrets Manager",
}
_LOOP: Final = "Fn::ForEach::"
_LOOP_NAME: Final = re.compile(r"\$\{([A-Za-z0-9]+)\}|&\{([A-Za-z0-9]+)\}")
_ZONES: Final = ("a", "b", "c")


class Names(Protocol):
    """What a template's names stand for in the stack it is deployed as."""

    region: str | Unknown

    def ref(self, name: str) -> Any:  # noqa: ANN401
        """Return what ``Ref`` gives for a parameter, pseudo parameter or resource."""
        ...

    def get_att(self, name: str, attribute: str) -> Any:  # noqa: ANN401
        """Return what ``Fn::GetAtt`` gives for an attribute of a resource."""
        ...

    def import_value(self, name: str | Unknown) -> Any:  # noqa: ANN401
        """Return the value another stack exports as ``name``."""
        ...

    def stack_output(self, stack: str | Unknown, output: str | Unknown) -> Any:  # noqa: ANN401
        """Return an output of another stack, found by its name."""
        ...

    def include(self, location: str | Unknown) -> Any:  # noqa: ANN401
        """Return the content of a file ``AWS::Include`` names, or ``None``."""
        ...


class Evaluator:
    """Evaluates the values and conditions of one stack's template."""

    def __init__(
        self, names: Names, mappings: Mapping[str, Any], conditions: Mapping[str, Any]
    ) -> None:
        """Evaluate against ``names`` and the template's own sections."""
        self.names = names
        self.mappings = mappings
        self.conditions = conditions
        self._decided: dict[str, bool | Unknown] = {}
        self._deciding: set[str] = set()
        self._depth = 0
        self._loop_items = 0
        self.skipped: list[tuple[str, str]] = []
        """Code and message for each loop that was not, or not wholly, unrolled."""
        self._functions: dict[str, Callable[[Any], Any]] = {
            "Ref": self._ref,
            "Fn::GetAtt": self._get_att,
            "Fn::Sub": self._sub,
            "Fn::Join": self._join,
            "Fn::Split": self._split,
            "Fn::Select": self._select,
            "Fn::FindInMap": self._find_in_map,
            "Fn::If": self._if,
            "Fn::ImportValue": lambda a: self.names.import_value(text_of(self.value(a))),
            "Fn::GetStackOutput": self._stack_output,
            "Fn::Base64": self.value,
            "Fn::Cidr": self._cidr,
            "Fn::GetAZs": self._zones,
            "Fn::Length": self._length,
            "Fn::ToJsonString": lambda a: document_text(self.value(a)),
            **{f"Fn::{n}": self._bool(f"Fn::{n}") for n in ("Equals", "And", "Or", "Not")},
        }

    # Values

    def value(self, node: Any) -> Any:  # noqa: ANN401
        """Return a value with every function in it evaluated.

        The result may be :data:`~.values.NO_VALUE`; inside a mapping or a list, entries that
        give it are left out.
        """
        if isinstance(node, str):
            return self._literal(node) if "{{resolve:" in node else node
        if isinstance(node, Mapping):
            if len(node) == 1:
                [(name, argument)] = node.items()
                if name in self._functions:
                    return self._call(name, argument)
                if name.startswith("Fn::"):
                    return unknown(f"{name} is not a function this version reads")
            found = {k: self.value(v) for k, v in node.items()}
            return {k: v for k, v in found.items() if v is not NO_VALUE}
        if isinstance(node, list):
            return [v for v in map(self.value, node) if v is not NO_VALUE]
        return node

    def text(self, node: Any) -> str | Unknown:  # noqa: ANN401
        """Return a value as a string."""
        found = self.value(node)
        return "" if found is NO_VALUE else text_of(found)

    def _call(self, name: str, argument: Any) -> Any:  # noqa: ANN401
        self._depth += 1
        try:
            if self._depth > MAX_DEPTH:
                return unknown(f"functions nested more than {MAX_DEPTH} levels deep")
            return self._functions[name](argument)
        except _MisusedError as exc:
            return unknown(f"{name}: {exc}")
        finally:
            self._depth -= 1

    def _literal(self, text: str) -> str | Unknown:
        found = _DYNAMIC.search(text)
        if found is None:
            return text
        store = _DYNAMIC_FROM.get(found[1], found[1])
        shown = _DYNAMIC.sub(lambda m: f"${{resolve:{m[1]}:{m[2]}}}", text)
        return deployed(f"a value in {store}", shown)

    # Functions

    def _ref(self, argument: Any) -> Any:  # noqa: ANN401
        name = self.value(argument)
        if isinstance(name, Unknown):
            return name
        return self.names.ref(_string(name, "the name"))

    def _get_att(self, argument: Any) -> Any:  # noqa: ANN401
        parts = argument.split(".", 1) if isinstance(argument, str) else argument
        if not isinstance(parts, list) or len(parts) < 2:
            msg = "needs a resource and an attribute"
            raise _MisusedError(msg)
        name = self.value(parts[0])
        attribute = joined([self.text(p) for p in parts[1:]], ".")
        if isinstance(name, Unknown):
            return name
        if isinstance(attribute, Unknown):
            return attribute
        return self.names.get_att(_string(name, "the resource"), attribute)

    def _stack_output(self, argument: Any) -> Any:  # noqa: ANN401
        if not isinstance(argument, Mapping):
            msg = "needs a stack and an output"
            raise _MisusedError(msg)
        names = (self.text(argument.get(n)) for n in ("StackName", "OutputName"))
        return self.names.stack_output(*names)

    def _sub(self, argument: Any) -> Any:  # noqa: ANN401
        own: Mapping[str, Any] = {}
        template = argument
        if isinstance(argument, list) and argument:
            template = argument[0]
            if len(argument) > 1 and isinstance(argument[1], Mapping):
                own = argument[1]
        if not isinstance(template, str):
            msg = "needs a string"
            raise _MisusedError(msg)
        parts: list[str | Unknown] = []
        last = 0
        for match in _PLACEHOLDER.finditer(template):
            parts.append(template[last : match.start()])
            last = match.end()
            name = match[1].strip()
            if name.startswith("!"):
                parts.append(f"${{{name[1:]}}}")
            elif name in own:
                parts.append(self.text(own[name]))
            else:
                parts.append(self._named(name))
        parts.append(template[last:])
        whole = joined(p for p in parts if p != "")
        return self._literal(whole) if isinstance(whole, str) and "{{resolve:" in whole else whole

    def _named(self, name: str) -> str | Unknown:
        head, dot, attribute = name.partition(".")
        found = self.names.get_att(head, attribute) if dot else self.names.ref(name)
        return "" if found is NO_VALUE else text_of(found)

    def _join(self, argument: Any) -> Any:  # noqa: ANN401
        delimiter, items = _pair(argument, "a delimiter and a list")
        found = self.value(items)
        if isinstance(found, Unknown):
            return found
        if not isinstance(found, list):
            msg = "needs a list"
            raise _MisusedError(msg)
        return joined([text_of(v) for v in found], str(self.value(delimiter)))

    def _split(self, argument: Any) -> Any:  # noqa: ANN401
        delimiter, source = _pair(argument, "a delimiter and a string")
        mark, text = self.value(delimiter), self.text(source)
        if not isinstance(mark, str) or not mark:
            msg = "needs a delimiter"
            raise _MisusedError(msg)
        if isinstance(text, Unknown):
            return pieces(text, mark) or text
        return list(text.split(mark))

    def _select(self, argument: Any) -> Any:  # noqa: ANN401
        which, source = _pair(argument, "an index and a list")
        index, items = self.value(which), self.value(source)
        if isinstance(index, Unknown):
            return index
        position = _whole(index, "the index")
        if isinstance(items, Unknown):
            # Two items of one unknown list are two different values.
            inner = (items.text or "").removeprefix("${").removesuffix("}")
            return items.with_text(f"${{{inner or 'unknown'}.{position}}}")
        if not isinstance(items, list) or not 0 <= position < len(items):
            msg = f"the list has no item {position}"
            raise _MisusedError(msg)
        return items[position]

    def _find_in_map(self, argument: Any) -> Any:  # noqa: ANN401
        if not isinstance(argument, list) or len(argument) not in (3, 4):
            msg = "needs a map and two keys"
            raise _MisusedError(msg)
        name, *keys = (self.text(a) for a in argument[:3])
        if isinstance(name, Unknown):
            return name
        table = self.mappings.get(name)
        found = _lookup(table, keys)
        if found is not None:
            # A map holds plain values; with the language extensions it may hold functions.
            return found if isinstance(found, Unknown) else hidden_as(self.value(found), keys[-1])
        extra = argument[3] if len(argument) == 4 else None
        if isinstance(extra, Mapping) and "DefaultValue" in extra:
            return self.value(extra["DefaultValue"])
        shown = ".".join(str(plain(k)) for k in keys)
        msg = f"map {name} has no entry {shown}"
        raise _MisusedError(msg)

    def _if(self, argument: Any) -> Any:  # noqa: ANN401
        if not isinstance(argument, list) or len(argument) != 3:
            msg = "needs a condition and two values"
            raise _MisusedError(msg)
        name, yes, no = argument
        decided = self.condition(name) if isinstance(name, str) else self.test(name)
        if not isinstance(decided, Unknown):
            return self.value(yes if decided else no)
        first, second = self.value(yes), self.value(no)
        if first is not NO_VALUE and find_unknown(first) is None and first == second:
            return first
        return decided.with_text("${unknown}")

    def _cidr(self, argument: Any) -> Any:  # noqa: ANN401
        if not isinstance(argument, list) or len(argument) < 2:
            msg = "needs a block and a count"
            raise _MisusedError(msg)
        block, *numbers = (self.value(a) for a in argument)
        for given in (block, *numbers):
            if isinstance(given, Unknown):
                return given
        count = _whole(numbers[0], "the count")
        try:
            network = ipaddress.ip_network(str(block), strict=False)
        except ValueError:
            msg = f"{block} is not an address block"
            raise _MisusedError(msg) from None
        bits = _whole(numbers[1], "the size") if len(numbers) > 1 else 32 - network.prefixlen
        prefix = network.max_prefixlen - bits
        if not 0 < count <= _MAX_CIDRS or not network.prefixlen <= prefix <= network.max_prefixlen:
            msg = f"{block} cannot be cut into {count} blocks of {bits} bits"
            raise _MisusedError(msg)
        if count > 1 << (prefix - network.prefixlen):
            msg = f"{block} has no room for {count} blocks of {bits} bits"
            raise _MisusedError(msg)
        first = network.network_address
        return [f"{first + (n << bits)}/{prefix}" for n in range(count)]

    def _zones(self, argument: Any) -> Any:  # noqa: ANN401
        region = self.text(argument) or self.names.region
        if isinstance(region, Unknown):
            return region
        reason = (
            f"Fn::GetAZs gives the zones of the account that deploys; {region}a, {region}b and "
            f"{region}c assumed"
        )
        return [Assumed(f"{region}{letter}", reason) for letter in _ZONES]

    def _length(self, argument: Any) -> Any:  # noqa: ANN401
        found = self.value(argument)
        if isinstance(found, Unknown):
            return found
        if not isinstance(found, list):
            msg = "needs a list"
            raise _MisusedError(msg)
        return len(found)

    def _bool(self, name: str) -> Callable[[Any], Any]:
        return lambda argument: self.test({name: argument})

    # Conditions

    def condition(self, name: str) -> bool | Unknown:
        """Return whether a named condition holds, or an unknown when it cannot be decided."""
        if name in self._decided:
            return self._decided[name]
        if name not in self.conditions:
            return unknown(f"condition {name} is not in the template")
        if name in self._deciding:
            return unknown(f"condition {name} refers to itself")
        if len(self._deciding) >= MAX_DEPTH:
            return unknown(f"conditions refer to each other more than {MAX_DEPTH} levels deep")
        self._deciding.add(name)
        try:
            found = self.test(self.conditions[name])
        finally:
            self._deciding.discard(name)
        self._decided[name] = found
        return found

    def test(self, node: Any) -> bool | Unknown:  # noqa: ANN401
        """Return whether a condition expression holds."""
        if isinstance(node, Mapping) and len(node) == 1:
            [(name, argument)] = node.items()
            if name == "Condition" and isinstance(argument, str):
                return self.condition(argument)
            if name == "Fn::Equals" and isinstance(argument, list) and len(argument) == 2:
                return self._equals(*argument)
            if name in ("Fn::And", "Fn::Or") and isinstance(argument, list):
                return self._any_or_all([self.test(a) for a in argument], every=name == "Fn::And")
            if name == "Fn::Not" and isinstance(argument, list) and len(argument) == 1:
                found = self.test(argument[0])
                return found if isinstance(found, Unknown) else not found
        value = self.value(node)
        if isinstance(value, Unknown):
            return value
        if str(value).lower() in ("true", "false"):
            return str(value).lower() == "true"
        return unknown("a condition that is neither true nor false")

    def _equals(self, left: Any, right: Any) -> bool | Unknown:  # noqa: ANN401
        first, second = (_revealed(self.value(side)) for side in (left, right))
        for side in (first, second):
            missing = find_unknown(side)
            if missing is not None:
                return missing
        if isinstance(first, list | Mapping) or isinstance(second, list | Mapping):
            return bool(first == second)
        return text_of(first) == text_of(second)

    @staticmethod
    def _any_or_all(parts: list[bool | Unknown], *, every: bool) -> bool | Unknown:
        decides = not every
        if decides in [p for p in parts if not isinstance(p, Unknown)]:
            return decides
        missing = find_unknown(list(parts))
        return every if missing is None else missing

    # Structure: loops and included files

    def expanded(self, node: Any) -> Any:  # noqa: ANN401
        """Return raw template data with ``Fn::ForEach`` loops unrolled and includes in place."""
        if isinstance(node, list):
            return [self.expanded(item) for item in node]
        if not isinstance(node, Mapping):
            return node
        out: dict[str, Any] = {}
        for key, item in node.items():
            if key.startswith(_LOOP):
                out.update(self._loop(key.removeprefix(_LOOP), item))
            elif key == "Fn::Transform" and _is_include(item):
                given = item.get("Parameters")
                location = given.get("Location") if isinstance(given, Mapping) else None
                found = self.names.include(self.text(location))
                if len(node) == 1 and found is not None and not isinstance(found, Mapping):
                    return self.expanded(found)
                if isinstance(found, Mapping):
                    out.update(self.expanded(found))
            else:
                out[key] = self.expanded(item)
        return out

    def _loop(self, label: str, argument: Any) -> dict[str, Any]:  # noqa: ANN401
        if not isinstance(argument, list) or len(argument) != 3:
            self._skip("loop_not_read", f"loop {label} is not a name, a list and a body")
            return {}
        name, collection, body = argument
        items = self.value(collection)
        if not isinstance(name, str) or not isinstance(items, list) or not isinstance(body, dict):
            why = (
                items.reason_text() if isinstance(items, Unknown) else "its parts have other types"
            )
            self._skip("loop_not_read", f"loop {label} was not unrolled: {why}")
            return {}
        out: dict[str, Any] = {}
        for item in items:
            text = text_of(item)
            if isinstance(text, Unknown):
                why = text.reason_text()
                self._skip("loop_not_read", f"loop {label} leaves out an item: {why}")
                continue
            self._loop_items += len(body)
            if self._loop_items > MAX_LOOP_ITEMS:
                most = f"loops make more than {MAX_LOOP_ITEMS} entries; the rest is left out"
                self._skip("too_many_loop_items", most)
                return out
            out.update(self.expanded(_with_item(body, name, text)))
        return out

    def _skip(self, code: str, message: str) -> None:
        if (code, message) not in self.skipped and len(self.skipped) < _MAX_SKIPPED:
            self.skipped.append((code, message))


class _MisusedError(Exception):
    """A function got arguments it does not take."""


def _revealed(value: Any) -> Any:  # noqa: ANN401
    if not isinstance(value, Hidden):
        return value
    return (
        unknown("the value of a NoEcho parameter is not given")
        if value.real is None
        else (value.real)
    )


def _string(value: Any, what: str) -> str:  # noqa: ANN401
    if not isinstance(value, str):
        msg = f"{what} is not text"
        raise _MisusedError(msg)
    return value


def _pair(argument: Any, what: str) -> tuple[Any, Any]:  # noqa: ANN401
    if not isinstance(argument, list) or len(argument) != 2:
        msg = f"needs {what}"
        raise _MisusedError(msg)
    return argument[0], argument[1]


def _whole(value: Any, what: str) -> int:  # noqa: ANN401
    try:
        return int(str(value))
    except ValueError:
        msg = f"{what} is not a whole number"
        raise _MisusedError(msg) from None


def _is_include(item: Any) -> bool:  # noqa: ANN401
    return isinstance(item, Mapping) and item.get("Name") == "AWS::Include"


def _lookup(table: Any, keys: list[str | Unknown]) -> Any:  # noqa: ANN401
    """Return a map's entry; for a key that is not known, the entry when all of them agree."""
    found = [table]
    missing: Unknown | None = None
    for key in keys:
        maps = [f for f in found if isinstance(f, Mapping)]
        if isinstance(key, Unknown):
            missing = key if missing is None else missing.merge(key)
            found = [v for m in maps for v in list(m.values())[:_MAX_SCAN]]
        else:
            found = [m[key] for m in maps if key in m]
    if not found:
        return None
    if missing is not None and any(f != found[0] for f in found[1:]):
        return missing.with_text("${unknown}")
    return found[0]


def _with_item(node: Any, name: str, item: str) -> Any:  # noqa: ANN401
    """Return a loop's body for one item: ``${Name}``, ``&{Name}`` and ``Ref: Name`` filled."""

    def fill(text: str) -> str:
        def one(match: re.Match[str]) -> str:
            if match[1] == name:
                return item
            if match[2] == name:
                return re.sub(r"[^A-Za-z0-9]", "", item)
            return match[0]

        return _LOOP_NAME.sub(one, text)

    if isinstance(node, str):
        return fill(node)
    if isinstance(node, list):
        return [_with_item(v, name, item) for v in node]
    if isinstance(node, Mapping):
        if len(node) == 1 and node.get("Ref") == name:
            return item
        return {fill(k): _with_item(v, name, item) for k, v in node.items()}
    return node
