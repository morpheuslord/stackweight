"""Names and sentences the questions are made of."""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from typing import Final

__all__ = ["doing", "happened", "how_often", "one_of", "slug", "unique"]

_PAST: Final[Mapping[str, str]] = {
    **{"send": "sent", "make": "made", "buy": "bought", "sell": "sold", "get": "fetched"},
    **{"put": "put", "read": "read", "write": "written", "see": "seen", "take": "taken"},
    **{"pay": "paid", "give": "given", "find": "found", "run": "run", "set": "set"},
    **{"build": "built", "begin": "begun", "start": "started", "submit": "submitted"},
}
"""Past participles that the rule below gets wrong."""
_VERBS: Final = frozenset(
    {"add", "book", "browse", "call", "cancel", "change", "charge", "check", "close", "comment"}
    | {"complete", "convert", "copy", "create", "delete", "download", "edit", "encode", "export"}
    | {"fetch", "follow", "import", "index", "like", "list", "load", "open", "order", "place"}
    | {"play", "poll", "post", "process", "publish", "refresh", "refund", "remove", "render"}
    | {"report", "request", "resize", "save", "scan", "search", "share", "ship", "show", "stream"}
    | {"sync", "track", "transcode", "update", "upload", "use", "view", "watch"}
    | _PAST.keys()
)
"""Verbs an action's name may start with. Any other name is used as it is."""
_VOWEL: Final = re.compile(r"(?!uni|use|eu|one)[aeiou]", re.I)
_DOUBLED: Final = frozenset({"ship", "submit", "stop", "drop", "plan"})
_NOT_NAME: Final = re.compile(r"[^a-z0-9]+")
_HUMP: Final = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_LONGEST: Final = 40


def slug(text: str) -> str:
    """Return a name a load file can use: lower case, digits and underscores."""
    parted = _HUMP.sub("_", text)
    plain = _NOT_NAME.sub("_", parted.lower()).strip("_")[:_LONGEST].strip("_")
    return plain if plain[:1].isalpha() else f"n_{plain}" if plain else "work"


def unique(name: str, taken: Iterable[str]) -> str:
    """Return ``name``, with a number when it is taken."""
    used = set(taken)
    found, number = name, 1
    while found in used:
        number += 1
        found = f"{name}_{number}"
    return found


def _past(verb: str) -> str:
    if verb in _PAST:
        return _PAST[verb]
    if verb.endswith("e"):
        return f"{verb}d"
    if verb.endswith("y") and verb[-2:-1] not in "aeiou":
        return f"{verb[:-1]}ied"
    return f"{verb}{verb[-1]}ed" if verb in _DOUBLED else f"{verb}ed"


def _split(action: str) -> tuple[str, str] | None:
    """Split ``share_photo`` into its verb and what it is done to."""
    verb, _, rest = action.partition("_")
    return (verb, rest.replace("_", " ")) if rest and verb in _VERBS else None


def _is_many(noun: str) -> bool:
    return noun.endswith("s") and not noun.endswith(("ss", "us", "is"))


def _with_article(noun: str) -> str:
    if _is_many(noun):
        return noun
    return f"{'an' if _VOWEL.match(noun) else 'a'} {noun}"


def _part(action: str, names: Mapping[str, str]) -> tuple[str, str] | None:
    """Return ``use`` or ``run`` and the part of the system, for the names this program gives."""
    verb, _, rest = action.partition("_")
    label = names.get(rest)
    return (verb, label) if label is not None and verb in ("use", "run") else None


def doing(action: str, names: Mapping[str, str]) -> str:
    """Return an action as something to do: ``Share a photo`` for ``share_photo``.

    Args:
        action: Its name in the load file.
        names: What people call the parts of the system, by the key in an action's name.
    """
    if (part := _part(action, names)) is not None:
        return f"{'A request to' if part[0] == 'use' else 'A run of'} {part[1]}"
    parts = _split(action)
    if parts is None:
        return action.replace("_", " ").capitalize()
    return f"{parts[0].capitalize()} {_with_article(parts[1])}"


def happened(action: str, names: Mapping[str, str]) -> str:
    """Return an action as something that happened: ``a photo is shared``."""
    if (part := _part(action, names)) is not None:
        return f"{part[1]} {'is used' if part[0] == 'use' else 'runs'}"
    parts = _split(action)
    if parts is None:
        return f"{action.replace('_', ' ')} happens"
    verb, noun = parts
    return f"{_with_article(noun)} {'are' if _is_many(noun) else 'is'} {_past(verb)}"


def one_of(action: str, names: Mapping[str, str]) -> str:
    """Return one event of an action after "for each": ``photo``, ``request to api``."""
    if (part := _part(action, names)) is not None:
        return f"{'request to' if part[0] == 'use' else 'run of'} {part[1]}"
    parts = _split(action)
    if parts is None:
        return f"time {action.replace('_', ' ')} happens"
    verb, noun = parts
    return noun if not _is_many(noun) else f"time {noun} are {_past(verb)}"


def how_often(action: str, source: str, names: Mapping[str, str]) -> str:
    """Return the question how many times an action follows another."""
    each = one_of(source, names)
    part = _part(action, names)
    if part is not None and part[0] == "run":
        return f"How many times does {part[1]} run for each {each}?"
    what = doing(action, names)
    return f"For each {each}, how many times is this done: {what[0].lower()}{what[1:]}?"
