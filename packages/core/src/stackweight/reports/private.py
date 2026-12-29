"""Find and leave out what does not belong in a public report.

:func:`private_details` names the kinds of private text in a report without repeating them.
:func:`public_settings` keeps only values that say nothing about whose stack it is: numbers,
choices, and words that the provider or the catalog uses itself. :func:`quoted` makes any text safe
to show in a comment on GitHub.
"""

from __future__ import annotations

import re
from collections.abc import Collection
from typing import Any, Final

from stackweight.hiding.names import is_script_name, is_secret_name
from stackweight.hiding.values import hide_message

__all__ = ["LEFT_OUT", "fenced", "private_details", "public_settings", "quoted"]

LEFT_OUT: Final = "left out"
"""What stands for a value that may be private."""

_KINDS: Final = (
    ("an account number", re.compile(r"(?<!\d)(?<!\d\.)\d{12}(?!\.?\d)")),
    ("an ARN", re.compile(r"\barn:aws[a-z-]*:[a-z0-9-]+:[a-z0-9-]*:\d{12}:", re.IGNORECASE)),
    (
        "a subscription, tenant or project id",
        re.compile(
            r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.IGNORECASE
        ),
    ),
    ("an e-mail address", re.compile(r"\b[\w.+-]{1,64}@[\w-]{1,63}(?:\.[\w-]{2,63}){1,5}\b")),
    (
        "an IP address",
        re.compile(r"(?<![\d.])(?!(?:0|10|127|172|192)\.)(?:\d{1,3}\.){3}\d{1,3}(?!\.?\d)"),
    ),
)
_FIGURE: Final = re.compile(
    r"\b\w{0,60}(?:bytes|month|requests|tier_start|tier_end)\w{0,60}[\"']?:[ \t]*[\"']?\d+"
)
"""A figure of usage or a step of a price, which can have as many digits as an account number."""
_SIZE: Final = re.compile(
    r"(?:db|cache|kafka|ml|dms|search|dax)\.[a-z]\w{1,8}\.\w{4,12}"
    r"|[a-z]{1,3}\d\w{0,5}(?:-\w{1,8})?\.(?:\d{0,3}x?large|metal(?:-\w{2,6})?|nano|micro|small|medium)"
    r"(?:\.\w{6,10})?"
    r"|(?:Standard|Basic|Premium|GP|MO|B|HS|BC)_[A-Za-z0-9_]{1,24}"
    r"|[a-z]\d[a-z]?-(?:standard|highmem|highcpu|ultramem|megamem|micro|small|medium)(?:-\d{1,3})?"
    r"|v?\d{1,4}(?:\.\d{1,4}){0,3}"
    r"|[a-z]{2}(?:-[a-z]{2,9}){1,3}-?\d[a-z]?"
)
"""Machine sizes, versions and regions: names that the providers gave."""
_NAMES: Final = re.compile(
    r"(?:^|_)(?:name|names|tags|tags_all|labels|arn|id|ids|identifier|prefix|description|domain"
    r"|domains|host|hostname|email|owner|username|user|url|uri|path|bucket|cidr|ip)$"
)
_CONTROL: Final = re.compile(r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\u2028-\u202e\u2060-\u206f\ufeff]+")
_MAX_DEPTH: Final = 8


def private_details(text: str) -> list[str]:
    """Return the kinds of private details that ``text`` seems to hold, without the details."""
    text = _FIGURE.sub(" ", text)
    found = [what for what, pattern in _KINDS if pattern.search(text)]
    if hide_message(text) != text:
        found.append("a password, key or token")
    return found


def quoted(text: str, longest: int = 120) -> str:
    """Return ``text`` as inline code: one line, no links, no mentions, nothing invisible."""
    plain = " ".join(_CONTROL.sub(" ", text).replace("`", "'").split())
    cut = plain if len(plain) <= longest else plain[: longest - 1] + "…"
    return f"`{cut}`" if cut else "nothing"


def fenced(text: str, language: str = "") -> str:
    """Return ``text`` as a code block that nothing in it can end."""
    longest = max((len(run) for run in re.findall(r"`+", text)), default=0)
    fence = "`" * max(3, longest + 1)
    return f"{fence}{language}\n{text.rstrip()}\n{fence}"


def _public_text(value: str, known: Collection[str]) -> bool:
    return value == "" or value.lower() in known or _SIZE.fullmatch(value) is not None


def _is_private_name(name: str) -> bool:
    return is_secret_name(name) or is_script_name(name) or _NAMES.search(name.lower()) is not None


def public_settings(
    settings: dict[str, Any], known: Collection[str]
) -> tuple[dict[str, Any], list[str]]:
    """Return the settings without private values, and the names of what was left out.

    Args:
        settings: Settings of one resource.
        known: Words, in lower case, that the catalog or the price list uses itself.
    """
    lost: list[str] = []

    def kept(value: Any, name: str, where: str, depth: int) -> Any:  # noqa: ANN401
        if value is None or isinstance(value, bool):
            return value
        if depth > _MAX_DEPTH or (_is_private_name(name) and value not in ("", [], {})):
            lost.append(where)
            return LEFT_OUT
        if isinstance(value, int | float):
            return value
        if isinstance(value, list):
            return [kept(v, name, where, depth + 1) for v in value]
        if isinstance(value, dict):
            return {
                k: kept(v, str(k), f"{where}.{k}", depth + 1)
                for k, v in value.items()
                if isinstance(k, str)
            }
        if isinstance(value, str) and _public_text(value, known):
            return value
        lost.append(where)
        return LEFT_OUT

    out = {name: kept(value, name, name, 0) for name, value in settings.items()}
    return out, sorted(set(lost))
