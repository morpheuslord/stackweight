"""What a definition asks for: ``GET /api/cart`` or ``https://shop.example.com/checkout``."""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Final, Self
from urllib.parse import parse_qsl, urlsplit

__all__ = ["RequestLine", "RequestLineError"]

_METHOD: Final = re.compile(r"^([A-Za-z]+)\s+(\S.*)$")
_HOST: Final = re.compile(
    r"^[a-z0-9]([a-z0-9_-]*[a-z0-9])?(\.[a-z0-9_]([a-z0-9_-]*[a-z0-9])?)*$", re.IGNORECASE
)
_SCHEMES: Final = {"http": 80, "https": 443, "ws": 80, "wss": 443, "grpc": 443, "tcp": 0, "tls": 0}
_METHODS: Final = frozenset(
    {"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS", "CONNECT", "TRACE"}
)


class RequestLineError(ValueError):
    """The text names no request."""


@dataclass(frozen=True, slots=True)
class RequestLine:
    """One request, as a balancer sees it.

    Attributes:
        method: The method, in capitals.
        host: The host name in small letters; empty when the text gives none.
        path: The path, always with a leading ``/``.
        scheme: ``https``, ``http`` ...; empty when the text gives none.
        port: The port; 0 when neither the text nor the scheme says.
        query: The query string's values.
        headers: Header values, names in small letters.
    """

    method: str = "GET"
    host: str = ""
    path: str = "/"
    scheme: str = ""
    port: int = 0
    query: Mapping[str, str] = field(default_factory=dict)
    headers: Mapping[str, str] = field(default_factory=dict)

    @classmethod
    def read(cls, text: str, headers: Mapping[str, str] | None = None) -> Self:
        """Read ``[METHOD ](/path | host/path | scheme://host/path)``.

        Raises:
            RequestLineError: When it is none of these.
        """
        rest, method = text.strip(), "GET"
        found = _METHOD.match(rest)
        if found is not None:
            method, rest = found.group(1).upper(), found.group(2).strip()
            if method not in _METHODS:
                msg = f"{found.group(1)!r} is no HTTP method"
                raise RequestLineError(msg)
        if not rest or rest.upper() in _METHODS or re.search(r"\s", rest):
            msg = (
                f"give a request like 'GET /api/cart' or 'https://shop.example.com/', got {text!r}"
            )
            raise RequestLineError(msg)
        if rest.startswith("/"):
            rest = "//" + rest  # no host
        elif "://" not in rest:
            rest = "//" + rest
        try:
            split = urlsplit(rest)
            port, host = split.port or 0, split.hostname or ""
        except ValueError as exc:
            msg = f"{text!r} is no url: {exc}"
            raise RequestLineError(msg) from None
        if split.scheme and split.scheme not in _SCHEMES:
            msg = f"{split.scheme!r} is no scheme that a balancer takes"
            raise RequestLineError(msg)
        if (host and not _HOST.match(host)) or (split.scheme and not host):
            msg = f"{host or text!r} is no host name"
            raise RequestLineError(msg)
        return cls(
            method=method,
            host=host.lower(),
            path=split.path or "/",
            scheme=split.scheme,
            port=port or _SCHEMES.get(split.scheme, 0),
            query=dict(parse_qsl(split.query, keep_blank_values=True)),
            headers={k.lower(): v for k, v in (headers or {}).items()},
        )
