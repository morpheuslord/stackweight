"""Find what is secret in a file whose text the code reads, with ``file("token.txt")``.

A configuration file in JSON or YAML has names that say which of its values are secret. Any other
text (a script, a key, a token on a line) is taken as a secret whole.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Final

from stackweight.hiding.names import is_secret_name
from stackweight.hiding.values import Hider, worth_looking_for
from stackweight.yamlsafe import YamlLoadError, load_yaml

__all__ = ["secrets_of_files"]

_TOKEN: Final = re.compile(r"(?=\S*\d)(?=\S*[A-Za-z])[\w+/=~!@#$%^&*-]{8,}")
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
    return frozenset(s for text in texts for s in _of_file(text) if worth_looking_for(s))
