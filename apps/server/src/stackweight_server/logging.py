"""Structured JSON logging with secret redaction."""

from __future__ import annotations

import logging
import re
import sys
from collections.abc import Mapping, MutableMapping
from typing import Any, TextIO

import structlog

from stackweight_server.settings import Settings

REDACTED = "[redacted]"

#: Keys whose values are never logged.
SECRET_KEY_PATTERN = re.compile(r"password|secret|token|key|authorization|cookie", re.IGNORECASE)

#: Agent keys (``swk_<project short id>_<base32>``) anywhere inside a string.
AGENT_KEY_PATTERN = re.compile(r"swk_[A-Za-z0-9]+_[A-Za-z2-7=]+")

_MAX_DEPTH = 8


def _redact_value(value: object, depth: int = 0) -> object:
    if depth > _MAX_DEPTH:
        return REDACTED
    if isinstance(value, str):
        return AGENT_KEY_PATTERN.sub(REDACTED, value)
    if isinstance(value, bytes):
        return REDACTED
    if isinstance(value, Mapping):
        return {str(k): _redact_item(str(k), v, depth + 1) for k, v in value.items()}
    if isinstance(value, list | tuple | set | frozenset):
        return [_redact_value(v, depth + 1) for v in value]
    return value


def _redact_item(key: str, value: object, depth: int) -> object:
    if key != "event" and SECRET_KEY_PATTERN.search(key):
        return REDACTED
    return _redact_value(value, depth)


def redact_secrets(  # pylint: disable=unused-argument  # structlog processor signature
    logger: object,  # noqa: ARG001
    method_name: str,  # noqa: ARG001
    event_dict: MutableMapping[str, Any],
) -> MutableMapping[str, Any]:
    """Structlog processor that removes secret fields and agent keys from an event.

    Args:
        logger: The wrapped logger (unused).
        method_name: The log method name (unused).
        event_dict: The event being logged.

    Returns:
        The event with secret-looking keys replaced and agent keys masked in strings.
    """
    for key in list(event_dict):
        event_dict[key] = _redact_item(key, event_dict[key], 0)
    return event_dict


def configure_logging(settings: Settings, stream: TextIO | None = None) -> None:
    """Configure structlog to write one JSON object per line.

    Args:
        settings: Server settings; ``log_level`` sets the threshold.
        stream: Where to write. Defaults to standard output.
    """
    level = logging.getLevelNamesMapping()[settings.log_level]
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.format_exc_info,
            redact_secrets,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(level),
        logger_factory=structlog.PrintLoggerFactory(file=stream or sys.stdout),
        cache_logger_on_first_use=False,
    )
