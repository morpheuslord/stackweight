"""Read a load definition under other addresses, or with some of its parts swapped.

A definition names resources by address. When a system moves to another framework, or two
versions of it are compared, the same resource has another address; :func:`rename_targets`
gives the definition that says the same thing about the new names.
"""

from __future__ import annotations

import functools
import json
import re
from collections.abc import Callable, Mapping
from dataclasses import replace
from typing import Any, Final

from stackweight.load.definitions import CompiledDefinitions, compile_definitions
from stackweight.yamlsafe import load_yaml

__all__ = ["address_renamer", "compile_data", "definition_data", "rename_targets"]

_INDEX: Final = re.compile(r"\[[^\]]*\]$")


def definition_data(definitions: CompiledDefinitions) -> dict[str, Any]:
    """Return the definition's YAML as plain data, a fresh copy that may be changed."""
    data = load_yaml(definitions.source)
    return data if isinstance(data, dict) else {}


def compile_data(data: Mapping[str, Any], source: str | None = None) -> CompiledDefinitions:
    """Compile a definition given as plain data.

    Args:
        data: What :func:`definition_data` returned, changed or not.
        source: The text the result says it came from; the data as JSON when not given.

    Raises:
        DefinitionError: When the data is not a valid definition.
    """
    compiled = compile_definitions(json.dumps(data, default=str, ensure_ascii=False))
    return compiled if source is None else replace(compiled, source=source)


def address_renamer(names: Mapping[str, str]) -> Callable[[str], str]:
    """Return a function that gives a target's new name.

    Besides the addresses in ``names`` it knows the groups they form (``aws_instance.api`` and
    ``aws_instance.api[*]`` when every ``aws_instance.api[...]`` moved to one other group) and
    the nodes derived from them (``aws_db_instance.main#standby``).
    """
    groups: dict[str, set[str]] = {}
    for old, new in names.items():
        if _INDEX.search(old):
            groups.setdefault(_INDEX.sub("", old), set()).add(_INDEX.sub("", new))
    bases = {old: next(iter(new)) for old, new in groups.items() if len(new) == 1}

    def rename(target: str) -> str:
        found = names.get(target)
        if found is not None:
            return found
        body, mark, derived = target.partition("#")
        if mark and (body in names or body in bases):
            return f"{rename(body)}#{derived}"
        if body.endswith("[*]") and body[:-3] in bases:
            return bases[body[:-3]] + "[*]"
        return bases.get(target, target)

    return rename


def _walk(value: Any, rename: Callable[[str], str]) -> Any:  # noqa: ANN401
    if isinstance(value, str):
        return rename(value)
    if isinstance(value, list):
        return [_walk(item, rename) for item in value]
    if isinstance(value, dict):
        return {rename(str(key)): _walk(item, rename) for key, item in value.items()}
    return value


def rename_targets(
    definitions: CompiledDefinitions, names: Mapping[str, str]
) -> CompiledDefinitions:
    """Return the definition with every address in ``names`` replaced; its source stays.

    Only whole values that are an address change, so a description that mentions one is left
    alone. The same object comes back when nothing in it is renamed.
    """
    changed = tuple(sorted((old, new) for old, new in names.items() if old != new))
    if not changed:
        return definitions
    # What it says now, not its source: it may have been renamed before.
    text = definitions.original.model_dump_json(exclude_unset=True, by_alias=True)
    renamed = _renamed(text, changed)
    return definitions if renamed is None else replace(renamed, source=definitions.source)


@functools.lru_cache(maxsize=16)
def _renamed(text: str, names: tuple[tuple[str, str], ...]) -> CompiledDefinitions | None:
    """Return the definition under other names, or None when it has none of them.

    A comparison evaluates many versions of one system with the same definition.
    """
    data = json.loads(text)
    renamed = _walk(data, address_renamer(dict(names)))
    return None if renamed == data else compile_data(renamed)
