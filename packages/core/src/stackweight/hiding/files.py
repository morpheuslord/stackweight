"""Find what is secret in a file: one the code reads, or the code itself.

A configuration file in JSON or YAML has names that say which of its values are secret. Any other
text (a script, a key, a token on a line) is taken as a secret whole.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Final

from stackweight.hiding.names import is_secret_name
from stackweight.hiding.values import Hider, hide_message, hide_secret, worth_looking_for
from stackweight.yamlsafe import YamlLoadError, load_yaml, load_yaml_all

__all__ = ["holds_secret", "secrets_of_files"]

_TOKEN: Final = re.compile(r"(?=\S*\d)(?=\S*[A-Za-z])[\w+/=~!@#$%^&*-]{8,}")
_PHRASE: Final = re.compile(r"(?=.{20})[A-Za-z]+(?:[-_ ][A-Za-z]+){3,}")
"""A password made of words, as password managers offer it: all that a file holds."""
_WRITTEN: Final = re.compile(
    r"""([A-Za-z_][\w.-]{0,120})["']?\s{0,8}[:=]\s{0,8}(?:"([^"\n]*)"|'([^'\n]*)')"""
)
"""A name and the text it is set to, as Terraform, Bicep and JSON write it."""
_DECLARED: Final = re.compile(
    r"""variable\s{1,8}"([^"\n]+)"\s{0,8}\{([^{}]*)\}|param\s{1,8}(\w+)\s{1,8}\w+\s*=\s*'([^'\n]*)'"""
)
_DEFAULT: Final = re.compile(r"""\bdefault\s{0,8}=\s{0,8}"([^"\n]*)\"""")
_SENSITIVE: Final = re.compile(r"\bsensitive\s{0,8}=\s{0,8}true\b")
_KUBERNETES_SECRET: Final = re.compile(r"^kind:\s*[\"']?Secret\b", re.MULTILINE)
_MAX_DOCUMENT: Final = 1_000_000


def _document(text: str) -> object:
    if len(text) > _MAX_DOCUMENT:
        return None
    try:
        return load_yaml(text)
    except (YamlLoadError, ValueError, RecursionError):
        return None


def _of_file(text: str) -> set[str]:
    hider = Hider()
    found = _document(text)
    if isinstance(found, dict | list):
        hider.value(found)
        return hider.found
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    for name, equals, value in (line.partition("=") for line in lines):
        if equals and is_secret_name(name.removeprefix("export ")):
            hider.secret(value.strip("\"' "))
    tokens = lines if all(_TOKEN.fullmatch(line) for line in lines) else []
    return {text, text.strip(), *tokens, *hider.found}


def secrets_of_files(texts: Iterable[str]) -> frozenset[str]:
    """Return the texts to hide wherever they turn up, from the files the code read."""
    return frozenset(
        s
        for text in texts
        for s in _of_file(text)
        if worth_looking_for(s) or (s == text.strip() and _PHRASE.fullmatch(s))
    )


def _is_written_out(name: str, value: str) -> bool:
    """Whether a setting holds its secret itself, and not where to find it."""
    return is_secret_name(name) and "${" not in value and hide_secret(value) != value


def _declares_one(text: str) -> bool:
    for variable, body, parameter, value in _DECLARED.findall(text):
        given = _DEFAULT.search(body) if variable else None
        if given is not None and _SENSITIVE.search(body) and hide_secret(given[1]) != given[1]:
            return True
        name, held = (variable, given[1]) if given is not None else (parameter, value)
        if _is_written_out(name, held):
            return True
    return False


def _documents(text: str) -> list[object]:
    if len(text) > _MAX_DOCUMENT:
        return []
    try:
        return list(load_yaml_all(text))
    except (YamlLoadError, ValueError, RecursionError):
        return []


def holds_secret(name: str, text: str) -> bool:
    """Whether a code file has a password, a key or a token written in it.

    Args:
        name: The file's name; JSON and YAML are read, other files searched.
        text: What is in it.
    """
    if hide_message(text) != text or _KUBERNETES_SECRET.search(text) or _declares_one(text):
        return True
    if any(_is_written_out(n, a or b) for n, a, b in _WRITTEN.findall(text)):
        return True
    if not name.lower().endswith((".yaml", ".yml", ".json", ".template")):
        return False
    hider = Hider()
    for document in _documents(text):
        hider.value(document)
    return bool(hider.found)
