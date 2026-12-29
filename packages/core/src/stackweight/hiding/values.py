"""Replace secret values by ``***``, on their own and inside longer texts.

What the estimate, the links and the diagram need stays: the host of an address, an ARN, a
region or a size, a reference such as ``${aws_db_instance.main.password}``. So a database
address reads ``postgres://***@db.example.com:5432/***``.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator
from typing import Any, Final

from stackweight.hiding.names import is_plain_name, is_script_name, is_secret_name, may_be_a_number
from stackweight.hiding.scripts import hidden_script, is_script
from stackweight.yamlsafe import MarkedDict

__all__ = [
    "HIDDEN",
    "Hider",
    "hide_message",
    "hide_named",
    "hide_secret",
    "worth_looking_for",
]

HIDDEN: Final = "***"
"""What is shown for a value that was hidden."""

_ORDINARY: Final = frozenset(
    {"", "true", "false", "enabled", "disabled", "required", "optional", "none", "null", "auto"}
    | {"default", "yes", "no", "on", "off", "hours", "minutes", "days", "seconds", "string"}
    | {"securestring", "bearer", "jwt", HIDDEN, "(not kept)"}
)
"""Values that are choices, or say that there is no value."""
_REFERENCE: Final = re.compile(
    r"\$\{[^{}]*\}|\{\{(?:[^{}]|\{[^{}]*\})*\}\}|\$\([^()]*\)|@Microsoft\.KeyVault\([^()]*\)"
)
_PLAIN: Final = re.compile(
    r"arn:aws[a-z-]*:\S+"
    r"|/subscriptions/\S+|projects/[^/\s]+/\S+|https://[\w-]+\.vault\.azure\.net/secrets/[\w/-]+"
    r"|https?://sqs\.[a-z0-9-]+\.amazonaws\.com/\d+/[\w.-]+|(?:s3|gs)://[\w.-]+"
    r"|[a-z]{2}(?:-[a-z]+){1,3}-?\d[a-z]?"
    r"|(?:db|cache|kafka|ml|dms|search)\.[a-z]\w+\.\w+|[a-z]\d\w*(?:-\w+)?\.(?:\d*x?large|metal"
    r"|nano|micro|small|medium)(?:\.search)?|(?:Standard|Basic|Premium|GP|MO|B)_\w+"
    r"|[a-z]\d[a-z]?-(?:standard|highmem|highcpu|micro|small|medium)(?:-\d+)?"
    r"|(?:vpc|subnet|sg|ami|rtb|igw|eni|i|vol|snap|acl|eipalloc|pcx|tgw|fs|lt|vpce)-[0-9a-f]{8,17}"
    r"|(?:10|127|172\.(?:1[6-9]|2\d|3[01])|192\.168)(?:\.\d{1,3}){1,3}(?:/\d{1,2})?|0\.0\.0\.0/0"
    r"|v?\d{1,3}(?:\.\d{1,3}){0,2}"
)
"""Values that are places, sizes, versions and ids, whatever setting holds them."""
_URL: Final = re.compile(
    r"^((?:jdbc:)?[a-z][a-z0-9+.-]{1,30})://(?:([^\s/@\"']*)@)?"
    r"([a-z0-9][a-z0-9._-]*(?::\d+)?(?:,[a-z0-9][a-z0-9._-]*(?::\d+)?)*)(.*)$",
    re.IGNORECASE | re.DOTALL,
)
_HOST: Final = re.compile(
    r"[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9-]+)*"
    r"\.(?:com|net|org|io|dev|cloud|ai|app|co|tech|in|eu|uk|de|us|internal|local|cn|run|sh)"
    r"(?::\d{1,5})?",
    re.IGNORECASE,
)
_PAIRS: Final = re.compile(r"^[\w .-]+=[^;,]*(?:[;,][\w\s.-]+=[^;,]*)+[;,]?\s*$")
_KEPT_PAIR: Final = re.compile(
    r"(?:server|host|data ?source|addr\w*|network ?address|endpoint\w*|account ?name|port|protocol"
    r"|default ?endpoints ?protocol|database|initial ?catalog|ssl\w*|encrypt|abort ?connect)",
    re.IGNORECASE,
)

_LOGIN: Final = re.compile(r"(://)([^\s/@\"'<>]*:[^\s/@\"'<>]+|[^\s/@\"'<>:]{20,})@")
_TOKENS: Final = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)"
    r"|\b(?:AKIA|ASIA)[A-Z0-9]{16}\b|\bgh[pousr]_[A-Za-z0-9]{20,}|\bgithub_pat_\w{20,}"
    r"|\bglpat-[\w-]{16,}|\bxox[abeoprs]-[\w-]{10,}|\bsk-[A-Za-z0-9_-]{20,}"
    r"|\b[sr]k_(?:live|test)_\w{10,}|\bAIza[\w-]{30,}|\bSG\.[\w-]{16,}\.[\w-]{16,}"
    r"|\beyJ[\w-]{8,}\.eyJ[\w-]{8,}\.[\w-]*"
    r"|\btskey-[\w-]{10,}|\beyJhIjoi[\w+/=-]{40,}"  # Tailscale's keys, a tunnel's token
    r"|(?<=hooks\.slack\.com/)services/[\w/]+|(?<=/api/webhooks/)[\w/-]+"
    r"|(?<=[Bb]earer )[\w.~+/=-]{8,}|(?<=[Bb]asic )[\w+/]{12,}={0,2}",
    re.DOTALL,
)
_NAME: Final = r"[A-Za-z_][\w.-]{0,120}"
_VALUE: Final = (
    r"\"(?:[^\"\\\n]|\\.)*\"|'[^'\n]*'|\$\{[^{}]*\}[^\s\"',;&]*|[^\s\"',;&|>][^\s\"',;&]*"
)
_ASSIGNED: Final = re.compile(
    rf"({_NAME})([\"']?[ \t]*=[ \t]*|[\"'][ \t]*:[ \t]*|:[ \t]+)({_VALUE})"
)
_EQUALS: Final = re.compile(rf"({_NAME})([\"']?=)({_VALUE})")
_FLAG: Final = re.compile(rf"(--{_NAME})([ \t]+)({_VALUE})")
_LISTED: Final = re.compile(
    rf"(?:name|key):[ \t]*[\"']?({_NAME})[\"']?([ \t]*\n[ \t]*value:[ \t]*)({_VALUE})", re.I
)
_BLOCK: Final = re.compile(
    rf"^([ \t]*)((?:- )?[\"']?({_NAME})[\"']?:[ \t]*[|>][-+]?)[ \t]*\n"
    r"((?:\1[ \t]+.*(?:\n|\Z)|\n)+)",
    re.MULTILINE,
)
_HINT: Final = re.compile(
    r"pass|pwd|secret|token|cred|key|jwt|bearer|webhook|conn|salt|dsn|pin|otp|sas|pat", re.I
)
_STANDS_IN: Final = re.compile(
    r"\*\*\*|\{|\$(?:[{(]|[A-Za-z_]\w*$)|%(?:[({]|[a-z]$|[A-Za-z_]\w*%)", re.DOTALL
)
"""How something starts that stands for a password: ``$NAME``, ``{{ name }}``, ``%NAME%``, ``%s``.

``%24`` is the way an address writes a sign of the password itself.
"""
_CONNECTION: Final = re.compile(r"[\w .-]+=[^;\n]*(?:;[\w .-]+=[^;\n]*)+;?\s*")
_NEXT_PAIR: Final = re.compile(r";(?=[\w .-]+=|\s*$)")
_VALUE_KEYS: Final = frozenset({"value", "values", "default_value", "plain_text", "text"})
_SECRET_KINDS: Final = frozenset(
    {"securestring", "encrypted", "secret", "sensitive", "secret_text"}
)
_MAX_JSON: Final = 2_000_000
_MAX_SETTING: Final = 8_192
_MAX_HOST: Final = 2_048
_WORDS: Final = re.compile(r"[A-Za-z]+(?:[-_ ][A-Za-z]+)*")
_MIN_FOUND: Final = 8


def _is_object(value: object) -> bool:
    """Whether a value is plain data with names, and not a parser's own kind of mapping."""
    return type(value) in (dict, MarkedDict)


def _is_ordinary(text: str) -> bool:
    plain = text.strip()
    return (
        plain.lower() in _ORDINARY
        or _PLAIN.fullmatch(plain) is not None
        or _REFERENCE.fullmatch(plain) is not None
    )


def _hidden_document(text: str, change: Callable[[Any], Any]) -> str | None:
    """Return a JSON text with its values changed, or ``None`` when it is no such text."""
    if not text.lstrip().startswith(("{", "[")) or len(text) > _MAX_JSON:
        return None
    try:
        found = json.loads(text)
    except (ValueError, RecursionError):
        return None
    if not isinstance(found, dict | list):
        return None
    changed = change(found)
    if changed == found:
        return text
    gaps = (", ", ": ") if '": ' in text else (",", ":")
    return json.dumps(changed, ensure_ascii=False, separators=gaps)


def _hidden_address(match: re.Match[str]) -> str:
    scheme, login, host, rest = match.groups()
    who = f"{login if _REFERENCE.fullmatch(login) else HIDDEN}@" if login else ""
    return f"{scheme}://{who}{host}" + (f"/{HIDDEN}" if rest.strip("/") else rest)


def _hidden_pairs(text: str) -> str:
    def change(part: str) -> str:
        name, equals, value = part.partition("=")
        kept = not equals or _KEPT_PAIR.fullmatch(name.strip()) or _is_ordinary(value)
        return part if kept else f"{name}={HIDDEN}"

    return "".join(p if p in ";," else change(p) for p in re.split(r"([;,])", text))


def _secret_text(text: str) -> str:
    if len(text) <= _MAX_HOST and (_is_ordinary(text) or _HOST.fullmatch(text.strip())):
        return text
    document = _hidden_document(text, hide_secret)
    if document is not None:
        return document
    if len(text) > _MAX_SETTING:
        return HIDDEN
    address = _URL.match(text.strip())
    if address is not None:
        return _hidden_address(address)
    if _PAIRS.match(text.strip()):
        return _hidden_pairs(text)
    references = "".join(_REFERENCE.findall(text)) if "${" in text else ""
    return HIDDEN + references


def hide_secret(value: Any, name: str = "") -> Any:  # noqa: ANN401
    """Hide a value that is secret, at any depth; sizes, places and names inside it stay.

    Args:
        value: Plain data, or a parser's own value; what is not known stays as it is.
        name: The setting that holds it.
    """
    return _secret(value, name, {})


def hide_named(value: Any, name: str = "") -> Any:  # noqa: ANN401
    """Hide what the names in a variable, or its own name, say is secret.

    A template is left as it is: the variables it reads are hidden themselves.
    """
    return _named(value, name, {}, {})


type _Seen = dict[tuple[int, bool], Any]
"""What was made of each object and list, since a small template can use one a million times."""


def _secret(value: Any, name: str, seen: _Seen) -> Any:  # noqa: ANN401
    if isinstance(value, str):
        return _secret_text(value)
    if isinstance(value, list):
        key = id(value), may_be_a_number(name)
        if key not in seen:
            seen[key] = _same_or(value, [_secret(v, name, seen) for v in value])
        return seen[key]
    if _is_object(value):  # YAML also has numbers and true as names
        key = id(value), False
        if key not in seen:
            found = {
                k: v
                if is_plain_name(str(k)) and not isinstance(v, dict | list)
                else _secret(v, str(k), seen)
                for k, v in value.items()
            }
            seen[key] = _same_or(value, found)
        return seen[key]
    if isinstance(value, int | float) and not isinstance(value, bool) and may_be_a_number(name):
        return HIDDEN
    return value


def _named(value: Any, name: str, seen: _Seen, secrets: _Seen) -> Any:  # noqa: ANN401
    if is_secret_name(name):
        return value if isinstance(value, str) and "{{" in value else _secret(value, name, secrets)
    key = id(value), False
    if key in seen:
        return seen[key]
    found: Any
    if _is_object(value):
        found = {k: _named(v, str(k), seen, secrets) for k, v in value.items()}
    elif isinstance(value, list):
        found = [_named(v, "", seen, secrets) if isinstance(v, dict | list) else v for v in value]
    else:
        return value
    seen[key] = _same_or(value, found)
    return seen[key]


def _same_or(before: Any, after: Any) -> Any:  # noqa: ANN401
    """Return ``before`` when nothing in it was hidden, so that what is shared stays shared."""
    pairs = (
        zip(before.values(), after.values(), strict=True)
        if isinstance(before, dict)
        else zip(before, after, strict=True)
    )
    return before if all(a is b for a, b in pairs) else after


def worth_looking_for(text: str) -> bool:
    """Whether a secret can be looked for in other texts without hiding ordinary words."""
    return (
        len(text) >= _MIN_FOUND
        and HIDDEN not in text
        and not _is_ordinary(text)
        and _WORDS.fullmatch(text) is None
    )


def _hidden_login(match: re.Match[str]) -> str:
    login = match[2]
    password = login.partition(":")[2] or login
    return match[0] if _STANDS_IN.match(password) else f"{match[1]}{HIDDEN}@"


def _hidden_connection(text: str) -> str:
    """Hide the secrets of ``Server=db;Password=a&b``, where only ``;`` ends a value."""

    def change(part: str) -> str:
        name, _, value = part.partition("=")
        if not is_secret_name(name.strip()) or not value.strip():
            return part
        return f"{name}={_secret_text(value.strip().strip('"\''))}"

    return ";".join(change(p) for p in _NEXT_PAIR.split(text))


def hide_message(text: str) -> str:
    """Hide the secrets in a sentence, such as a warning or the reason a value is not known."""
    if "://" in text:
        text = _LOGIN.sub(_hidden_login, text)
    text = _TOKENS.sub(HIDDEN, text)
    if ";" in text and _HINT.search(text) and _CONNECTION.fullmatch(text):
        text = _hidden_connection(text)
    return _EQUALS.sub(_hidden_assignment, text) if "=" in text and _HINT.search(text) else text


def _hidden_assignment(match: re.Match[str]) -> str:
    name, between, value = match.groups()
    if not is_secret_name(name.rpartition("=")[2].lstrip("-")):
        return match[0]
    quote = value[0] if value[0] in "\"'" and len(value) > 1 else ""
    return f"{name}{between}{quote}{_secret_text(value.strip(quote) if quote else value)}{quote}"


def _hidden_listed(match: re.Match[str]) -> str:
    if not is_secret_name(match[1]):
        return match[0]
    return match[0][: match.start(3) - match.start()] + _secret_text(match[3].strip("\"'"))


def _hidden_block(match: re.Match[str]) -> str:
    if not is_secret_name(match[3]):
        return match[0]
    return f"{match[1]}{match[2]}\n{match[1]}  {HIDDEN}\n"


class Hider:
    """Hides the secrets in plain data and remembers them, to find their copies elsewhere."""

    def __init__(self) -> None:
        """Start with no secret found."""
        self.found: set[str] = set()

    def secret(self, value: Any, name: str = "") -> Any:  # noqa: ANN401
        """Hide a value that is secret and remember its texts."""
        return self._noted(value, hide_secret(value, name))

    def named(self, value: Any, name: str = "") -> Any:  # noqa: ANN401
        """Hide what the names in a variable or a setting say is secret, and remember it."""
        return self._noted(value, hide_named(value, name))

    def _noted(self, value: Any, hidden: Any) -> Any:  # noqa: ANN401
        if hidden == value:
            return value  # the same object: a parser's own kind of list stays what it is
        self.found.update(t for t in _changed(value, hidden) if worth_looking_for(t))
        return hidden

    def value(self, value: Any, name: str = "") -> Any:  # noqa: ANN401
        """Hide what is secret in the value of the setting ``name``, at any depth."""
        if isinstance(value, bool | int | float) or value is None:
            return self.secret(value, name) if is_secret_name(name) else value
        if is_secret_name(name):
            return self.secret(value, name)
        if isinstance(value, str):
            return self.text(value, name)
        if isinstance(value, list):
            return self._list(value, name)
        return self.mapping(value) if _is_object(value) else value

    def mapping(self, value: dict[str, Any], *, secret: bool = False) -> dict[str, Any]:
        """Hide the secrets of an object; ``{name, value}`` is one setting.

        Args:
            value: The object.
            secret: Whether it is a secret itself, so that its value is hidden.
        """
        label = next((v for k in ("name", "key", "Name", "Key") if (v := value.get(k))), None)
        kind = value.get("type")
        secret = (
            secret
            or (isinstance(label, str) and is_secret_name(label))
            or value.get("sensitive") is True
            or (isinstance(kind, str) and kind.lower() in _SECRET_KINDS)
        )
        return {
            k: self.secret(v, "password")
            if secret and str(k).lower() in _VALUE_KEYS
            else self.value(v, str(k))
            for k, v in value.items()
        }

    def _list(self, value: list[Any], name: str) -> list[Any]:
        """Hide the secrets of a list; what follows ``--password`` in a command is one."""
        out: list[Any] = []
        flag = False
        for item in value:
            out.append(self.secret(item) if flag else self.value(item, name))
            flag = (
                isinstance(item, str)
                and item.startswith("--")
                and "=" not in item
                and is_secret_name(item.lstrip("-"))
            )
        return out

    def text(self, text: str, name: str = "") -> str:
        """Hide the secrets inside a text that is not secret as a whole."""
        if len(text) < 4:
            return text
        if is_script_name(name) or is_script(text):
            return hidden_script(text)
        document = _hidden_document(text, self.value)
        if document is not None:
            return document
        text = hide_message(text)
        if not _HINT.search(text):
            return text
        if "\n" in text:
            text = _LISTED.sub(_hidden_listed, _BLOCK.sub(_hidden_block, text))
        if "--" in text:
            text = _FLAG.sub(_hidden_assignment, text)
        return _ASSIGNED.sub(_hidden_assignment, text) if ":" in text or "=" in text else text


def _changed(before: Any, after: Any, seen: set[int] | None = None) -> Iterator[str]:  # noqa: ANN401
    """Yield the texts that were hidden."""
    seen = set() if seen is None else seen
    if before is after or id(before) in seen:
        return
    if isinstance(before, str):
        if before != after:
            yield before.strip()
        return
    seen.add(id(before))
    if isinstance(before, list) and isinstance(after, list):
        for old, new in zip(before, after, strict=True):
            yield from _changed(old, new, seen)
    elif isinstance(before, dict) and isinstance(after, dict):
        for key, old in before.items():
            yield from _changed(old, after[key], seen)
