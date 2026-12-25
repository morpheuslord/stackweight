"""The hosts an application's settings name, without anything else of the settings.

Only the host, port, scheme and the variable's name are kept: never a path, a user, a
password or the rest of a value. One exception is the name of an SQS queue, which its address
has in the path.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping
from typing import Final

from stackweight.models.values import JSONValue

__all__ = ["MAX_HOSTS", "host_of", "hosts_in"]

MAX_HOSTS: Final = 200
"""Most hosts kept for one container or ConfigMap."""

_MAX_TEXT: Final = 65_536
_LABEL: Final = r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?"
_NAME: Final = rf"{_LABEL}(?:\.{_LABEL}){{0,12}}"
_URL: Final = re.compile(
    rf"\b([a-z][a-z0-9+.-]{{1,30}})://(?:[^\s/@\"']{{0,256}}@)?({_NAME})(?::([0-9]{{1,5}}))?", re.I
)
_PAIR: Final = re.compile(rf"(?<![\w.@/:-])({_NAME}):([0-9]{{2,5}})(?![\w.:-])", re.I)
_CLUSTER: Final = re.compile(
    rf"\b({_LABEL}(?:\.{_LABEL}){{1,6}}\.svc(?:\.cluster\.local)?)\b", re.I
)
_BARE: Final = re.compile(rf"{_NAME}\.?", re.I)
_HOST_KEY: Final = re.compile(
    r"(?:^|[_.-])(?:HOST|HOSTNAME|HOSTS|SERVER|SERVERS|ENDPOINT|ENDPOINTS|ADDR|ADDRESS|BROKER"
    r"|BROKERS|URL|URI|SERVICE|DSN)$",
    re.I,
)
_NOT_HOSTS: Final = frozenset({"localhost", "true", "false", "none", "null", "http", "https"})
_IPV4: Final = re.compile(r"[0-9]{1,3}(?:\.[0-9]{1,3}){3}")
_TIME: Final = re.compile(r"[0-9]+")
_QUEUE: Final = re.compile(
    r"https?://(sqs\.[a-z0-9-]+\.amazonaws\.com(?:\.cn)?)/(?:\d{12}/)?([A-Za-z0-9_-]{1,80}(?:\.fifo)?)",
    re.I,
)


def _useful(host: str) -> bool:
    return host not in _NOT_HOSTS and not _IPV4.fullmatch(host) and not _TIME.fullmatch(host)


def _found(name: str, text: str) -> Iterator[tuple[str, str | None, int | None]]:
    for match in _URL.finditer(text):
        yield match[2], match[1].lower(), int(match[3]) if match[3] else None
    for match in _PAIR.finditer(text):
        yield match[1], None, int(match[2])
    for match in _CLUSTER.finditer(text):
        yield match[1], None, None
    bare = text.strip()
    if _HOST_KEY.search(name) and len(bare) <= 253 and _BARE.fullmatch(bare):
        yield bare.rstrip("."), None, None


def hosts_in(settings: Iterable[tuple[str, str]]) -> list[JSONValue]:
    """Return the hosts that settings name.

    Args:
        settings: ``(name, text)`` of each setting: a variable, an argument, a file.

    Returns:
        ``{name, value}`` once per name and host, in order, at most :data:`MAX_HOSTS`; the
        value is ``scheme://host:port`` with the parts the setting gives. The address of an SQS
        queue keeps the queue's name, since every queue of a region has the same host; nothing
        else of a path is kept.
    """
    found: dict[tuple[str, str], tuple[str | None, int | None]] = {}
    queues: dict[tuple[str, str], str] = {}
    for name, text in settings:
        for match in _QUEUE.finditer(text[:_MAX_TEXT]):
            queues[(name, match[1].lower())] = match[2]
        for raw, scheme, port in _found(name, text[:_MAX_TEXT]):
            host = raw.lower()
            if not _useful(host):
                continue
            old = found.get((name, host), (None, None))
            fits = port if port is not None and 0 < port < 65_536 else None
            found[(name, host)] = (old[0] or scheme, old[1] or fits)
            if len(found) >= MAX_HOSTS:
                return _entries(found, queues)
    return _entries(found, queues)


def _entries(
    found: Mapping[tuple[str, str], tuple[str | None, int | None]],
    queues: Mapping[tuple[str, str], str],
) -> list[JSONValue]:
    return [
        {
            "name": name,
            "value": f"{scheme}://" * bool(scheme)
            + host
            + f":{port}" * bool(port)
            + (f"/{queues[name, host]}" if (name, host) in queues else ""),
        }
        for (name, host), (scheme, port) in found.items()
    ]


def host_of(value: str) -> str:
    """Return the host of a value written by :func:`hosts_in`."""
    return value.rpartition("://")[2].partition("/")[0].partition(":")[0]
