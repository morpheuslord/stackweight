"""Tell from the name of a setting whether its value is a secret.

Names are compared by their words, so ``DB_PASSWORD``, ``dbPassword`` and ``db-password`` are
the same. A name about a secret that does not hold it (``secret_arn``, ``token_ttl``,
``password_length``, ``enable_password_policy``) is not secret.
"""

from __future__ import annotations

import functools
import re
from typing import Final

__all__ = ["is_plain_name", "is_script_name", "is_secret_name", "may_be_a_number"]

_WORD: Final = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z]+|[0-9]+")
_PART: Final = re.compile(
    r"passw|passphrase|passcode|secret|credential|api_?key|connection_?str|conn_?str"
    r"|(?:private|secret|access|auth|shared|signing|encryption|master|license|account|client"
    r"|session|webhook|instrumentation|ingestion|integration|service|ssh|tailnet|tailscale)_?keys?(?:_|$)"
    r"|(?:^|_)(?:tokens?|jwt|webhooks?|bearer)(?:_|$)|token$"
    r"|(?:^|_)(?:pass|pwd|passwd|creds?|salt|dsn|pin|otp|sas|pat)$"
)
"""What makes a name secret, in its words joined by ``_``."""

_ABOUT: Final = frozenset(
    {"arn", "arns", "id", "ids", "identifier", "name", "names", "version", "versions", "length"}
    | {"policy", "policies", "type", "types", "ttl", "expiration", "expiry", "expires", "days"}
    | {"hours", "minutes", "seconds", "units", "rotation", "enabled", "disabled", "required"}
    | {"path", "paths", "file", "files", "manager", "store", "provider", "providers", "class"}
    | {"size", "min", "max", "count", "limit", "format", "algorithm", "mode", "region", "scope"}
    | {"scopes", "audience", "issuer", "host", "port", "username", "email", "ref", "refs", "from"}
    | {"selector", "description", "validity", "period", "window", "duration", "lifetime", "age"}
    | {"reuse", "status", "tags", "location", "source", "kind", "optional", "parameter", "engine"}
    | {"namespace", "schedule", "spec", "resource", "resources", "action", "actions", "group"}
    | {"pattern"}
)
"""Last words of a name that is about a secret, or that never holds one."""
_SETTING: Final = frozenset(
    {"sku", "tier", "zone", "zones", "family", "edition", "runtime", "protocol", "capacity"}
    | {"storage", "iops", "throughput", "replicas", "nodes", "instances", "cidr", "key", "domain"}
    | {"hostname", "endpoint", "address", "server", "database", "dbname", "image", "architecture"}
)
"""More last words that keep their value inside an object with a secret in it."""
_SWITCH: Final = frozenset(
    {"enable", "use", "has", "is", "manage", "create", "allow", "require", "disable", "generate"}
    | {"rotate", "recover", "force", "ignore", "skip", "max", "min", "with", "without", "existing"}
)
"""First words of a name that is a choice, not a value."""
_SCRIPT: Final = re.compile(
    r"^(?:user_data(?:_base_?64)?|custom_data|(?:metadata_)?(?:\w+_)?(?:startup|shutdown)_script"
    r"(?:_\w+)?|sysprep_\w+|inline_code|zip_file|command_to_execute|script)$"
)
_TOKEN_ADDRESS: Final = re.compile(r"(?:^|_)tokens?_(?:url|uri|endpoint)$")
"""Where a program asks for tokens: an address, and part of what the system reaches."""
_NUMBER: Final = re.compile(r"passw|passcode|passphrase|(?:^|_)(?:pin|pwd|otp|pass)$")


@functools.lru_cache(maxsize=16_384)
def _words(name: str) -> tuple[str, ...]:
    return tuple(w.lower() for w in _WORD.findall(name))


@functools.lru_cache(maxsize=16_384)
def is_secret_name(name: str) -> bool:
    """Whether a setting of this name holds a secret itself."""
    words = _words(name) if ":" not in name else ()  # IAM condition keys have a colon
    if not words or words[0] in _SWITCH or words[-1] in _ABOUT:
        return False
    joined = "_".join(words)
    if _TOKEN_ADDRESS.search(joined) and not {"webhook", "sas"}.intersection(words):
        return False
    return _PART.search(joined) is not None


@functools.lru_cache(maxsize=16_384)
def is_plain_name(name: str) -> bool:
    """Whether a setting keeps its value although the object it is in is secret.

    Sizes, places and names decide the price and the links, and are no secret.
    """
    words = _words(name)
    return bool(words) and not is_secret_name(name) and words[-1] in _ABOUT | _SETTING


@functools.lru_cache(maxsize=16_384)
def is_script_name(name: str) -> bool:
    """Whether a setting holds a script that runs on a machine."""
    return _SCRIPT.search("_".join(_words(name))) is not None


def may_be_a_number(name: str) -> bool:
    """Whether a number under this name is a password. ``max_tokens`` is not."""
    return _NUMBER.search("_".join(_words(name))) is not None
